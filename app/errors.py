"""Exception types shared by the controller and its feature modules."""


class PanelError(Exception):
    pass


class ValidationError(ValueError):
    pass


class ReadOnlyError(Exception):
    pass
