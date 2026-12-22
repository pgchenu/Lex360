"""Nature de la date d'un fascicule : première publication ou mise à jour (lex360.server.format_fascicule)."""

import pytest

from lex360.server.format_fascicule import fascicule_date_kind
from tests.samples import ms


@pytest.mark.parametrize("date, creation, first, kind", [
    # cas réels vérifiés en direct le 2026-12-16 (en-tête du fascicule)
    ("2025-06-10", "2025-06-05", None, "publication"),  # intégré 5 jours AVANT sa date
    ("2025-06-10", "2025-06-05", "2025-06-10T00:00:00Z", "publication"),
    ("2026-07-08", "2026-07-31", None, "publication"),
    ("2024-11-13", "2020-04-26", None, "update"),
    ("2024-06-17", "2021-03-13", "2021-03-01T00:00:00Z", "update"),
    ("2024-06-17", None, "2019-06-15T00:00:00Z", "update"),
    ("2024-06-17", None, None, None),
    (None, "2020-04-26", None, None),
])
def test_fascicule_date_kind(date, creation, first, kind):
    assert fascicule_date_kind(date and ms(date), creation and ms(creation), first) == kind
