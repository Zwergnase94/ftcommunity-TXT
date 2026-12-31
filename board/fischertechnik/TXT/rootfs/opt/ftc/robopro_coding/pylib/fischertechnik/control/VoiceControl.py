# -*- coding: utf-8 -*-
"""Stub for fischertechnik.control.VoiceControl."""


class VoiceControl:
    def __init__(self):
        self._listeners = {}

    def add_command_listener(self, cmd, callback):
        self._listeners[cmd] = callback

    def remove_command_listener(self, cmd):
        self._listeners.pop(cmd, None)
