"""Pi5 Touch Home – a Kezdőlap widgetjei. Új widget: a `widget_<név>.py` fájl és itt egy sor."""

WIDGETS = (
    "clock",
)

# Az első induláskor és az „Alaphelyzet” után: az óra az első oszlopban, a második sorban
DEFAULT = {"pages": [[{"id": "clock-1", "type": "clock", "x": 0, "y": 1, "w": 4, "h": 2}]]}
