class GambitError(Exception):
    """Base class for all gambit errors."""


class CodecError(GambitError):
    """The interval coder or the stored games are inconsistent."""


class ContainerError(GambitError):
    """The GMBT container blob is malformed."""


class CryptoError(GambitError):
    """Encryption/decryption failed."""


class BackendError(GambitError):
    """A storage backend failed."""


class ManifestError(GambitError):
    """A manifest is malformed or fails verification."""
