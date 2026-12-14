"""Прежний путь к утилитам для существующих плагинов."""

import sys

from Utils import vanguard_tools

sys.modules[__name__] = vanguard_tools
