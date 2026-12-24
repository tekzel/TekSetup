"""Qt compatibility shim supporting PySide6 and PyQt5."""

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Qt, Signal, QThread

    QT_BINDING = "PySide6"
except ImportError:
    from PyQt5 import QtCore, QtGui, QtWidgets
    from PyQt5.QtCore import Qt, pyqtSignal as Signal, QThread

    QT_BINDING = "PyQt5"

__all__ = ["QtCore", "QtGui", "QtWidgets", "Qt", "Signal", "QThread", "QT_BINDING"]
