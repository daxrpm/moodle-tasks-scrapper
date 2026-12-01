import pytest

from moodle_tasks.courses_cfg import (
    CoursesConfig, clean_course_title, load_courses, project_title,
)


@pytest.mark.parametrize("raw,clean", [
    ("DATA MINING Y MACHINE LEARNING (ICCD623) GR1CC_2026-2", "Data Mining y Machine Learning"),
    ("INGENIERÍA DE SOFTWARE II (ICCD632) GR1CC_2026-2", "Ingeniería de Software II"),
    ("COMPUTACIÓN DISTRIBUIDA (ICCD654) GR2CC_2026-2", "Computación Distribuida"),
    ("TECNOLOGÍAS DE SEGURIDAD (ICCD643) GR1CC_2026-2", "Tecnologías de Seguridad"),
    ("CÁLCULO CIVIL III", "Cálculo Civil III"),
])
def test_clean_course_title(raw, clean):
    assert clean_course_title(raw) == clean


def test_defaults_when_there_is_no_file(tmp_path):
    assert load_courses(tmp_path / "missing.toml") == CoursesConfig()
    assert load_courses(None) == CoursesConfig()


def test_reads_every_field(tmp_path):
    path = tmp_path / "courses.toml"
    path.write_text('folder = "Uni"\nignore = [5, 6]\ntimezone = "UTC"\n'
                    '[projects]\n"103115" = "Compu Distribuida"\n')
    cfg = load_courses(path)
    assert (cfg.folder, cfg.ignore, cfg.timezone) == ("Uni", frozenset({5, 6}), "UTC")
    assert cfg.projects == {103115: "Compu Distribuida"}


@pytest.mark.parametrize("text", [
    'folder = ""', 'ignore = ["a"]', 'timezone = "Mars/Base"',
    '[projects]\n"x" = "T"', '[projects]\n"1" = ""', "folder = 3",
])
def test_rejects_bad_values(tmp_path, text):
    path = tmp_path / "courses.toml"
    path.write_text(text)
    with pytest.raises(ValueError):
        load_courses(path)


def test_configured_title_beats_the_course_name():
    cfg = CoursesConfig(projects={1: "Compu Distribuida"})
    assert project_title(cfg, 1, "COMPUTACIÓN DISTRIBUIDA (ICCD654) GR2CC_2026-2") == "Compu Distribuida"
    assert project_title(cfg, 2, "REDES (ICCD1) G") == "Redes"
