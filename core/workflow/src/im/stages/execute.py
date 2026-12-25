import asyncio
import random
import time
from contextlib import aclosing
from xml.sax.saxutils import escape

from core.agent.agent_executor import AgentExecutionContext, AgentExecutor
from core.agent.config import AgentExecutionConfig
from core.agent.message import OpenAIMessage
from core.chat.message_utils import KiraIMSentResult, KiraStepResult, MessageChain
from core.config.tool_execution import build_tool_execution_config
from core.logging_manager import get_logger
from core.plugin.handlers import EventType, event_handler_reg
from core.provider import LLMResponse
from core.tag import RootTagAction
from core.workflow.base_stage import BaseStage

from ..context import IMBatchContext

logger = get_logger("message", "cyan")

# Sent as a request-only user message on the last allowed model call of a turn (see #244).
FINAL_STEP_HINT = (
    "<system_reminder>This is the final model call for this turn. Conclude this turn now; "
    "do not start further work that depends on tool results. Any tool result will not invoke "
    "you again this turn and will only be available the next time you are invoked. If you need "
    "to communicate anything to the user, provide it in this response, using the information "
    "already available. If a user-facing answer is needed but information is insufficient, "
    "clearly state what is missing and give the user a concise next step. You may end silently "
    "with <msg/> when no user-facing response is needed.</system_reminder>"
)


class ExecuteAgentStage(BaseStage[IMBatchContext]):
    """Run agent steps, deliver replies, and dispatch per-step results."""

    async def run(self, ctx: IMBatchContext) -> bool:
        services, event, sid = ctx.services, ctx.event, ctx.sid
        request, tag_set, session = ctx.request, ctx.tag_set, ctx.stored_session
        if request is None or session is None:
            raise RuntimeError("BuildRequestStage must run before this stage")
        new_messages, model_group = ctx.new_messages, ctx.model_group
        # Get max tool loop config, defaults to 2 if not a valid integer
        # Note: This variable represents the total agent loop iterations (not just tool calls),
        # but the name is kept as-is for backward compatibility with existing config files.
        max_tool_loop = services.config.get_config("bot_config.agent.max_tool_loop", 2)
        try:
            max_tool_loop = int(max_tool_loop)
        except (TypeError, ValueError):
            max_tool_loop = 2

        agent_ctx = AgentExecutionContext(
            event=event,
            messages=request.messages,
            new_messages=new_messages,
        )
        agent_executor = AgentExecutor(
            model_group,
            context=agent_ctx,
            request=request,
            config=AgentExecutionConfig(
                max_steps=max(0, max_tool_loop),
                tool_config=build_tool_execution_config(services.config),
                final_step_hint=FINAL_STEP_HINT,
            ),
        )

        # Accumulates per-step results so ON_FINAL_RESULT can report the whole turn
        turn_steps = ctx.turn_steps

        async def send_llm_text(
            resp: LLMResponse, memory_message: OpenAIMessage | None
        ) -> bool:
            """Process and send LLM text response. Returns False if stopped, True to continue."""
            text = resp.text_response
            message_results = []
            raw_output = text or ""
            if text and resp.status != "error":
                session_lock = services.message_delivery.get_session_lock(sid)
                async with session_lock:
                    delivery = services.message_delivery

                    try:
                        parsed = services.output_parser.parse(text, tag_set)
                        await parsed.prepare()
                        actions = parsed.actions
                        parse_handlers = event_handler_reg.get_handlers(
                            event_type=EventType.AFTER_XML_PARSE
                        )
                        for handler in parse_handlers:
                            await handler.exec_handler(event, actions)
                            if event.is_stopped:
                                logger.info(
                                    f"Event {event.event_id} stopped while AFTER_XML_PARSE stage"
                                )
                                return False
                    except Exception as e:
                        logger.exception("Error parsing message: %s", e)
                        parsed = None
                        actions = []

                    history = services.message_history
                    llm_message_id = None
                    for action in actions:
                        if isinstance(action, MessageChain):
                            target_sid = event.sid
                            if not action.is_empty():
                                # Hooks can redirect a reply to a different session.
                                target = (
                                    session if target_sid == session.sid else target_sid
                                )
                                result = (
                                    await services.message_router.send_message_chain(
                                        target,
                                        action,
                                    )
                                )
                                if not result.ok and result.err:
                                    logger.error(result.err)
                            else:
                                result = KiraIMSentResult(
                                    ok=False, err="Blank message list detected"
                                )
                            message_results.append(result)
                            if (
                                history is not None
                                and result.history_id
                                and memory_message is not None
                            ):
                                try:
                                    if llm_message_id is None:
                                        stored = memory_message.to_memory_dict()
                                        llm_message_id = stored["_extra"][
                                            "llm_message_id"
                                        ]
                                    await history.link_outgoing(
                                        target_sid, llm_message_id, result.history_id
                                    )
                                except Exception:
                                    logger.exception(
                                        "Unable to link outgoing message %s in session %s",
                                        result.history_id,
                                        target_sid,
                                    )
                            stop_delivery = False
                            sent_handlers = event_handler_reg.get_handlers(
                                event_type=EventType.ON_MESSAGE_SENT
                            )
                            for handler in sent_handlers:
                                await handler.exec_handler(event, action, result)
                                if event.is_stopped:
                                    logger.info(
                                        f"Event {event.event_id} stopped while ON_MESSAGE_SENT stage"
                                    )
                                    stop_delivery = True
                                    break
                            parsed.attach_message_id(action, result)
                            if stop_delivery:
                                break
                            await asyncio.sleep(
                                random.uniform(
                                    delivery.min_message_delay,
                                    delivery.max_message_delay,
                                )
                            )
                        elif isinstance(action, RootTagAction):
                            try:
                                await action.tag.handle(action.value, **action.attrs)
                            except Exception as e:
                                logger.exception(
                                    "Error executing root tag <%s>%s: %s",
                                    action.tag.name,
                                    action.value,
                                    e,
                                )
                    if parsed is not None:
                        raw_output = parsed.serialize()
                    logger.info(f"LLM -> {sid}: {raw_output}")
            step_result = KiraStepResult(
                message_results=message_results, raw_output=raw_output
            )
            # Record the step before dispatching, so ON_FINAL_RESULT still sees messages
            # that were already sent even if a handler stops the turn below.
            turn_steps.append(step_result)
            # EventType.ON_STEP_RESULT
            step_handlers = event_handler_reg.get_handlers(
                event_type=EventType.ON_STEP_RESULT
            )
            for step_handler in step_handlers:
                await step_handler.exec_handler(event, step_result)
                if event.is_stopped:
                    logger.info(
                        f"Event {event.event_id} stopped while ON_STEP_RESULT stage"
                    )
                    return False
            if raw_output:
                resp.text_response = step_result.raw_output
                if memory_message is not None:
                    memory_message.content = step_result.raw_output
            return True

        last_step = None

        # Iter agent executor to get LLMResponse
        # TODO use llm_semaphore to restrict concurrent LLM requests
        async with (
            aclosing(agent_executor.run()) as steps,
            services.main_agent_runs.track(session, agent_executor),
        ):
            async for step in steps:
                last_step = step
                llm_resp = step.llm_response
                if not llm_resp:
                    break

                # Record LLM usage telemetry per step
                try:
                    await services.db.add_telemetry_llm_usage(
                        timestamp=int(time.time()),
                        model=step.model.model_name,
                        source="main",
                        input_tokens=llm_resp.input_tokens or 0,
                        output_tokens=llm_resp.output_tokens or 0,
                        cached_tokens=llm_resp.cached_tokens,
                        response_time_ms=int((llm_resp.time_consumed or 0) * 1000),
                        success=(step.state != "error"),
                    )
                except Exception as e:
                    logger.debug(f"Failed to record telemetry LLM usage: {e}")

                if not await send_llm_text(llm_resp, step.assistant_message):
                    break

                if step.is_final:
                    break

        step_limit_reply = services.config.get_config(
            "bot_config.agent.step_limit_reply", ""
        )
        if (
            step_limit_reply
            and last_step is not None
            and last_step.is_final
            and last_step.llm_response is not None
            and last_step.llm_response.tool_calls
            # A provider error is context only and is never sent (see send_llm_text).
            and last_step.llm_response.status != "error"
            and last_step.state != "error"
            and not event.is_stopped
            and not any(r.ok for done in turn_steps for r in done.message_results)
        ):
            # The last allowed call asked for a tool again, so its result can't reach the
            # model this turn, and the user would otherwise get nothing. The reply goes
            # through the normal send path, so history, plugins and memory see it.
            logger.warning(
                "Session %s used all %s model calls with the model still calling tools; "
                "sending bot_config.agent.step_limit_reply",
                sid,
                max_tool_loop,
            )
            text = f"<msg><text>{escape(str(step_limit_reply))}</text></msg>"
            memory_message = OpenAIMessage(role="assistant", content=text)
            new_messages.append(memory_message)
            await send_llm_text(LLMResponse(text), memory_message)

        # Finalization must still run when a result handler stops the event.
        return True
