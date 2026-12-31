# -*- coding: utf-8 -*-
"""Stub for fischertechnik.control.RemoteControl."""


class RemoteControl:
    def __init__(self):
        self._listeners = {}

    def add_listener(self, name, callback):
        self._listeners[name] = callback

    def remove_listener(self, name):
        self._listeners.pop(name, None)
