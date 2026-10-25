"""Unpublished DesignCraft adapter candidate."""

from .native import NativeSession, SessionConfig

__version__ = "0.1.0.dev0"


def __getattr__(name):
    if name == "DesignCraftMcpServer":
        from .server import DesignCraftMcpServer

        return DesignCraftMcpServer
    raise AttributeError(name)


__all__ = ["NativeSession", "SessionConfig", "DesignCraftMcpServer", "__version__"]
