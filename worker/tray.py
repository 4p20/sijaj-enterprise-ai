from __future__ import annotations

import threading
from typing import Callable


def start_tray_icon(
    get_status_text: Callable[[], str],
    on_unload: Callable[[], None],
    on_quit: Callable[[], None],
) -> None:
    """Launch a lightweight Windows system tray status icon (gracefully no-ops if unavailable)."""
    def _run() -> None:
        try:
            import pystray
            from PIL import Image, ImageDraw
        except Exception:
            return

        img = Image.new("RGB", (64, 64), (9, 9, 11))
        draw = ImageDraw.Draw(img)
        draw.rectangle([6, 6, 58, 58], outline=(16, 185, 129), width=4)
        draw.polygon([(32, 16), (48, 26), (48, 42), (32, 52), (16, 42), (16, 26)], outline=(250, 250, 250), width=3)

        def _status_item(_icon):
            return get_status_text()

        menu = pystray.Menu(
            pystray.MenuItem(_status_item, lambda icon, item: None, enabled=False),
            pystray.MenuItem("Unload Local Model", lambda icon, item: on_unload()),
            pystray.MenuItem("Stop SIYAJ Worker", lambda icon, item: (icon.stop(), on_quit())),
        )
        icon = pystray.Icon("sijaj-worker", img, "SIYAJ LAN Worker", menu)
        try:
            icon.run()
        except Exception:
            pass

    t = threading.Thread(target=_run, daemon=True, name="sijaj-tray")
    t.start()
