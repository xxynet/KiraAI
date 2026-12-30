import warnings
from functools import wraps
from inspect import signature


def deprecated_field(old: str, new: str):
    """Keep a renamed dataclass field usable as a keyword and read/write property."""
    message = f"{old} is deprecated; use {new} instead"

    def get_value(self):
        warnings.warn(message, DeprecationWarning, stacklevel=2)
        return getattr(self, new)

    def set_value(self, value):
        warnings.warn(message, DeprecationWarning, stacklevel=2)
        setattr(self, new, value)

    def decorate(cls):
        original_init = cls.__init__
        position = list(signature(cls).parameters).index(new)

        @wraps(original_init)
        def initialize(self, *args, **kwargs) -> None:
            if old in kwargs:
                if len(args) > position or new in kwargs:
                    raise TypeError(f"Specify only {new} or deprecated {old}")
                warnings.warn(message, DeprecationWarning, stacklevel=2)
                kwargs[new] = kwargs.pop(old)
            original_init(self, *args, **kwargs)

        cls.__init__ = initialize
        setattr(cls, old, property(get_value, set_value, doc=message))
        return cls

    return decorate
