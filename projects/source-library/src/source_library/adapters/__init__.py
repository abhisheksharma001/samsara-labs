"""Adapter registry. To add a source format, add a module and one line here."""

from .aes import AesAdapter
from .base import Adapter, Parsed, Passage, Skip
from .bilara import BilaraAdapter
from .conllu import ConlluAdapter
from .html_page import HtmlPageAdapter
from .kanripo import KanripoAdapter
from .tei_cts import TeiCtsAdapter

ADAPTERS: dict[str, Adapter] = {
    adapter.name: adapter
    for adapter in (
        TeiCtsAdapter(),
        BilaraAdapter(),
        ConlluAdapter(),
        KanripoAdapter(),
        HtmlPageAdapter(),
        AesAdapter(),
    )
}

__all__ = ["ADAPTERS", "Adapter", "Parsed", "Passage", "Skip"]
