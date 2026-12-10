"""cadv — система учёта версий для CAD-проектов на build123d.

В скриптах деталей и сборок::

    from cadv import iface, Assembly
"""

__version__ = "0.6.0"

from .interfaces import iface  # noqa: E402

__all__ = ["iface", "Assembly", "__version__"]


def __getattr__(name):  # Assembly тянет build123d: импортируем лениво
    if name == "Assembly":
        from .build import Assembly

        return Assembly
    raise AttributeError(name)
