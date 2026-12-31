# -*- coding: utf-8 -*-
"""Lightweight logging compatibility stub for ROBO Pro Coding generated code."""
import logging as _logging

DEBUG = _logging.DEBUG
INFO = _logging.INFO
WARNING = _logging.WARNING
ERROR = _logging.ERROR
CRITICAL = _logging.CRITICAL


def init(level=_logging.INFO):
    _logging.basicConfig(level=level, format="[%(levelname)s] %(message)s")


def getLogger(name="txt"):
    return _logging.getLogger(name)
