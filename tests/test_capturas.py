"""Capturas de docs/img/: cada imagen tiene su comando en el README y muestra lo que dice."""

from __future__ import annotations

import sqlite3
import struct
from collections.abc import Iterator
from pathlib import Path

import capturas
import pytest

from asistente.db import RAIZ, conectar
from asistente.rag.ingesta import Fragmento, guardar

FRAGMENTOS = [
    Fragmento(
        "PRERREQUISITOS",
        35,
        "PRERREQUISITOS\nSolo el decano o coordinador correspondiente pueden autorizarlo.",
    ),
    Fragmento("PARQUEADERO", 65, "PARQUEADERO\nLos estudiantes usan el parqueadero del campus."),
]


@pytest.fixture
def docs() -> Iterator[sqlite3.Connection]:
    con = conectar(":memory:")
    guardar(con, "Documento de prueba", None, "sha", "2099-01-01", FRAGMENTOS)
    yield con
    con.close()


def _texto(lineas: list[capturas.Linea]) -> str:
    return "\n".join(linea.texto for linea in lineas)


def _repo(tmp_path: Path, readme: str, *imagenes: str) -> tuple[Path, Path]:
    carpeta = tmp_path / "docs" / "img"
    carpeta.mkdir(parents=True)
    for nombre in imagenes:
        (carpeta / f"{nombre}.png").write_bytes(b"")
    ruta = tmp_path / "README.md"
    ruta.write_text(readme, encoding="utf-8")
    return carpeta, ruta


def _bloque(nombre: str, comando: str | None) -> str:
    bloque = f"![x](docs/img/{nombre}.png)\n"
    if comando is not None:
        bloque += f"```bash\n.venv/bin/python scripts/capturas.py generar {comando}\n```\n"
    return bloque


# ------------------------------------------------------------------ README


def test_imagen_con_su_comando_debajo_pasa(tmp_path: Path) -> None:
    carpeta, readme = _repo(tmp_path, _bloque("evaluacion", "evaluacion"), "evaluacion")
    assert capturas.comprobar(carpeta, readme) == []


@pytest.mark.parametrize("comando", [None, "agente-plan", "evaluacion-vieja"])
def test_imagen_sin_su_comando_falla(tmp_path: Path, comando: str | None) -> None:
    carpeta, readme = _repo(tmp_path, _bloque("evaluacion", comando), "evaluacion")
    assert any("evaluacion.png" in p for p in capturas.comprobar(carpeta, readme))


def test_el_comando_de_la_imagen_siguiente_no_vale(tmp_path: Path) -> None:
    texto = _bloque("rag-respuesta", None) + _bloque("evaluacion", "rag-respuesta")
    carpeta, readme = _repo(tmp_path, texto, "rag-respuesta")
    assert capturas.comprobar(carpeta, readme)


def test_imagen_que_no_esta_en_el_readme_falla(tmp_path: Path) -> None:
    carpeta, readme = _repo(tmp_path, "# nada\n", "huerfana")
    assert any("huerfana.png" in p for p in capturas.comprobar(carpeta, readme))


def test_el_script_sale_con_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    carpeta, readme = _repo(tmp_path, "# nada\n", "evaluacion")
    monkeypatch.setattr(capturas, "DIR_IMG", carpeta)
    monkeypatch.setattr(capturas, "README", readme)
    assert capturas.main(["comprobar"]) == 1


def test_las_imagenes_del_repo() -> None:
    carpeta = RAIZ / "docs" / "img"
    assert sorted(p.stem for p in carpeta.glob("*.png")) == sorted(capturas.CAPTURAS)
    assert capturas.comprobar(carpeta, RAIZ / "README.md") == []
    for ruta in carpeta.glob("*.png"):
        datos = ruta.read_bytes()
        assert struct.unpack(">I", datos[16:20])[0] == 1200, ruta.name  # ancho, en IHDR
        assert len(datos) < 400 * 1024, ruta.name


# ------------------------------------------------------------------ contenido


def test_respuesta_con_cita_resaltada_de_dos_lineas_como_maximo(docs: sqlite3.Connection) -> None:
    lineas = capturas.pantalla_rag_respuesta(docs)
    assert "no es Gemini" in _texto(lineas)
    assert "estado: respondida" in _texto(lineas)
    cita = [li for li in capturas.envolver(lineas) if li.estilo == "cita"]
    assert 1 <= len(cita) <= 2


def test_abstencion_dice_por_que(docs: sqlite3.Connection) -> None:
    texto = _texto(capturas.pantalla_rag_abstencion(docs))
    assert "no aparece literalmente" in texto
    assert "no_verificable" in texto
    assert "No está en los documentos cargados." in texto


def test_el_agente_muestra_los_dos_rechazos() -> None:
    texto = _texto(capturas.pantalla_agente())
    assert "EJX9999 no existe" in texto
    assert "EJC2002 exige haber aprobado antes EJC2001" in texto
    assert "no es Gemini" in texto


def test_evaluacion_no_toca_las_corridas_guardadas() -> None:
    corridas = RAIZ / "evals" / "corridas"
    antes = {p.name: p.read_bytes() for p in corridas.iterdir()}
    texto = _texto(capturas.pantalla_evaluacion())
    assert {p.name: p.read_bytes() for p in corridas.iterdir()} == antes
    assert '"cumplen_lo_esperado": 17' in texto
    assert '"en_top_k": 28' in texto
    assert "dev 20/20" in texto and "test 8/10" in texto


def test_ninguna_linea_se_sale_del_ancho(docs: sqlite3.Connection) -> None:
    for lineas in (capturas.pantalla_rag_abstencion(docs), capturas.pantalla_agente()):
        assert max(len(li.texto) for li in capturas.envolver(lineas)) <= capturas.COLUMNAS


def test_dibujar_da_un_png_de_1200_px(tmp_path: Path) -> None:
    if not any(Path(f).exists() for f in capturas.FUENTES):
        pytest.skip("sin fuente monoespaciada en esta máquina")
    destino = tmp_path / "x.png"
    capturas.dibujar([capturas.Linea("cita " * 40, "cita")], destino)
    assert struct.unpack(">I", destino.read_bytes()[16:20])[0] == capturas.ANCHO
