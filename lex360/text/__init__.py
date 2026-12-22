"""Du flux brut de Lexis au texte lisible.

- `sse` : flux text/event-stream → HTML du document ;
- `dom` : aides communes de lecture du HTML (blocs, texte à plat) ;
- `plain` : HTML → texte brut (décisions) ;
- `markdown` : HTML → Markdown (doctrine, textes) ;
- `toc` : table des matières à identifiants `s1.2` et extraction de sections ;
- `fascicule` : paragraphes « § n », titre et dates d'un fascicule JurisClasseur.
"""

from lex360.text.dom import flat_text
from lex360.text.fascicule import (
    MAX_PARAGRAPHS,
    extract_paragraphs,
    fascicule_info,
    fascicule_title,
    parse_paragraph_spec,
)
from lex360.text.markdown import html_to_markdown
from lex360.text.plain import html_to_text
from lex360.text.sse import document_html, parse_sse, sse_events
from lex360.text.toc import build_toc, extract_sections, toc_to_dict

__all__ = [
    "MAX_PARAGRAPHS", "build_toc", "document_html", "extract_paragraphs", "extract_sections",
    "fascicule_info", "fascicule_title", "flat_text", "html_to_markdown", "html_to_text",
    "parse_paragraph_spec", "parse_sse", "sse_events", "toc_to_dict",
]
