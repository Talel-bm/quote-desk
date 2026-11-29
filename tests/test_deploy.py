"""What the Hugging Face Space receives (deploy/space.py)."""

from quote_desk import config
from quote_desk.deploy.space import files_to_upload, space_readme, stage


def test_upload_has_what_the_image_needs_and_nothing_private():
    files = set(files_to_upload(config.ROOT))
    for needed in (
        "Dockerfile",
        "uv.lock",
        "policy/authority.yaml",
        "web/package-lock.json",
        "data/raw/commodity_prices_worldbank.csv",
        "src/quote_desk/api/main.py",
        "src/quote_desk/storage/migrations/001_events_jobs_projections.sql",
    ):
        assert needed in files, needed
    assert not [f for f in files if ".env" in f or "generated" in f or "private" in f]


def test_space_readme_header_and_stage(tmp_path):
    assert space_readme("# Hi").startswith("---\ntitle: QuoteDesk")
    assert "app_port: 7860" in space_readme("")
    staged = stage(config.ROOT, tmp_path / "space")
    assert (tmp_path / "space" / "README.md").read_text(encoding="utf-8").startswith("---")
    assert len(staged) == len(files_to_upload(config.ROOT)) + 2  # + README, VERSION
    assert (tmp_path / "space" / "VERSION").exists()


def test_space_header_respects_hugging_face_limits():  # never again: upload refused
    line = next(x for x in space_readme("").splitlines() if x.startswith("short_description"))
    assert len(line.split(": ", 1)[1]) <= 60


def test_dockerfile_has_no_literal_backslash_n():  # never again: broke the Space build
    backslash = chr(92)
    text = (config.ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert backslash + "n" not in text  # a line break written as two characters
