class LoomexError(Exception):
    """An error that a flow or command-line caller can handle by code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
