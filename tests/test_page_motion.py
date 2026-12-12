"""Page-switch motion: subtle entry on all pages, reduced-motion safe."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ("404.html", "about.html", "admin.html", "change_password.html",
         "index.html", "login.html", "privacy.html", "register.html",
         "terms.html")


def test_page_switch_animation_all_pages():
    css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
    assert "@keyframes page-in" in css
    assert "--motion-page: 320ms" in css
    assert "main { animation: page-in 520ms var(--ease-out); }" in css
    assert "--ease-in:" in css and "--ease-in-out:" in css
    assert "transition:width" not in css
    assert "transform: translateY(22px)" in css
    assert "evidence-rise" in css and "stamp-in 460ms" in css
    assert "main, .panel-in { animation: none; }" in css
    for page in PAGES:
        html = (ROOT / "templates" / page).read_text(encoding="utf-8")
        assert '<main class="container">' in html
        assert "filename='style.css'" in html
        assert "viewport-fit=cover" in html
    assert "@view-transition { navigation: auto; }" in css
    assert "env(safe-area-inset-left)" in css
    assert ".skeleton-line" in css
