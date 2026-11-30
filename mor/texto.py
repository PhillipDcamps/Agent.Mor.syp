"""Utilidades de texto compartidas."""
import unicodedata


def normalizar(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar 'automático' con 'automatico'."""
    d = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in d if unicodedata.category(c) != "Mn")
