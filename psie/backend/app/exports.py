"""Export Excel (.xlsx) des mêmes données que les exports CSV existants : une seule feuille, en-tête
en gras, colonnes ajustées à leur contenu. Les valeurs texte doivent déjà être neutralisées contre les
formules Excel (voir le `_safe` de chaque routeur) avant d'arriver ici — ce module ne fait que la mise en page."""

import io

from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def to_xlsx(rows: list[list], filename: str, sheet_title: str = "Feuille1") -> Response:
    """`rows` : une ligne de classeur par élément (texte ou nombre), la première servant d'en-tête
    (mise en gras). Les lignes peuvent avoir des longueurs différentes (ex. un état financier)."""
    wb = Workbook()
    ws = wb.active
    ws.title = (sheet_title or "Feuille1")[:31]
    for row in rows:
        ws.append(row)
    if rows:
        for cell in ws[1]:
            cell.font = Font(bold=True)
        max_cols = max(len(r) for r in rows)
        widths = [0] * max_cols
        for row in rows:
            for i, v in enumerate(row):
                widths[i] = max(widths[i], len(str(v)) if v is not None else 0)
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = min(max(w, 8) + 2, 50)
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type=MEDIA_TYPE,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
