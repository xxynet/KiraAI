export interface PickerOption {
  value: string
  label: string
  group?: string
  groupId?: string
}

export function modelPickerOptions(
  provider: { id: string; name?: string },
  models: Record<string, { model_name?: string }> | string[] = {},
  group = provider.name || provider.id,
): PickerOption[] {
  const ids = Array.isArray(models) ? models : Object.keys(models)
  return ids.map(id => ({
    group,
    groupId: provider.id,
    value: `${provider.id}:${id}`,
    label: Array.isArray(models) ? id : models[id]?.model_name || id,
  }))
}

export function filterPickerOptions(options: PickerOption[], query: string) {
  const terms = query.toLowerCase().trim().split(/\s+/)
  const groups = new Map<string, PickerOption[]>()
  for (const option of options) {
    const text = [option.group, option.label, option.value].join(' ').toLowerCase()
    if (!terms.every(term => text.includes(term))) continue
    const key = option.groupId ?? option.group ?? ''
    const group = groups.get(key)
    if (group) group.push(option)
    else groups.set(key, [option])
  }
  return groups
}
