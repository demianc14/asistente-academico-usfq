"""Capturas de docs/img/: salida real del código, dibujada como una terminal.

  python scripts/capturas.py rag-respuesta          (imprime en la terminal)
  python scripts/capturas.py generar [captura ...]  (dibuja docs/img/*.png)
  python scripts/capturas.py comprobar              (cada imagen tiene su comando en el README)

No llama a Gemini ni a la red: el LLM es siempre un cliente de guion. Lo que se ejecuta de
verdad es la búsqueda, la verificación de citas, `verificar_plan` y las evaluaciones.
Las dos capturas del RAG necesitan la base con los documentos ingeridos.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from asistente.agente import planificar
from asistente.db import RAIZ, RUTA_DB, conectar
from asistente.evaluacion.agente import base_de_ejemplo, cargar_escenarios, cliente_de_guion
from asistente.evaluacion.rag import cargar_preguntas
from asistente.llm import ClienteDeGuion
from asistente.planificador import Plan, verificar_plan
from asistente.rag.busqueda import buscar
from asistente.rag.responder import Respuesta, responder
from asistente.rag.verificar import Borrador, Cita, verificar

README = RAIZ / "README.md"
DIR_IMG = RAIZ / "docs" / "img"
CAPTURAS = ("rag-respuesta", "rag-abstencion", "agente-plan", "evaluacion")

ANCHO = 1200
MARGEN = 40
TAMANO_LETRA = 28  # en un celular la imagen se ve a un tercio: menos que esto no se lee
ALTO_LINEA = 40
COLUMNAS = 66  # lo que cabe entre márgenes con una fuente monoespaciada de ese tamaño
FUENTES = (
    "/System/Library/Fonts/Menlo.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
)

Estilo = Literal["comando", "normal", "titulo", "ok", "error", "cita", "tenue"]
COLORES: dict[Estilo, str] = {
    "comando": "#7ee787",
    "normal": "#e6edf3",
    "titulo": "#79c0ff",
    "ok": "#7ee787",
    "error": "#ff7b72",
    "cita": "#0d1117",
    "tenue": "#9da7b3",
}
FONDO = "#0d1117"
RESALTADO = "#f2cc60"

PREGUNTA_CON_RESPUESTA = "¿Quién puede autorizar el sobrepaso de un prerrequisito?"
EVIDENCIA = "Solo el decano o coordinador correspondiente pueden autorizarlo"
PREGUNTA_SIN_RESPUESTA = "¿Cuánto cuesta el parqueadero mensual para estudiantes?"


@dataclass(frozen=True)
class Linea:
    texto: str = ""
    estilo: Estilo = "normal"


def _comando(comando: str) -> list[Linea]:
    return [Linea(f"$ {comando}", "comando"), Linea()]


# ------------------------------------------------------------------ RAG


def _guion_rag(borrador: Borrador, veces: int) -> ClienteDeGuion:
    return ClienteDeGuion([borrador.model_dump_json()] * veces)


def _exigir(respuesta: Respuesta, estado: str, motivo: str | None) -> None:
    if (respuesta.estado, respuesta.motivo) != (estado, motivo):
        raise RuntimeError(
            f"se esperaba {estado}/{motivo} y salió {respuesta.estado}/{respuesta.motivo}: "
            "¿está la base ingerida? (python -m asistente.rag.ingesta)"
        )


def pantalla_rag_respuesta(con: sqlite3.Connection) -> list[Linea]:
    fragmento = next(
        (r for r in buscar(con, PREGUNTA_CON_RESPUESTA) if EVIDENCIA in " ".join(r.texto.split())),
        None,
    )
    if fragmento is None:
        raise RuntimeError(
            "la búsqueda no trajo la evidencia: corre python -m asistente.rag.ingesta"
        )
    borrador = Borrador(
        abstenerse=False,
        respuesta="El sobrepaso de un prerrequisito solo lo puede autorizar el decano o "
        "coordinador correspondiente.",
        citas=[Cita(fragmento_id=fragmento.id, texto=EVIDENCIA)],
    )
    respuesta = responder(con, _guion_rag(borrador, 1), PREGUNTA_CON_RESPUESTA)
    _exigir(respuesta, "respondida", None)
    return [
        *_comando("python scripts/capturas.py rag-respuesta"),
        Linea("LLM: cliente de guion (no es Gemini). La verificación es real.", "tenue"),
        Linea(),
        Linea(f"Pregunta: {PREGUNTA_CON_RESPUESTA}", "titulo"),
        Linea(),
        Linea(respuesta.texto),
        Linea(),
        Linea("Cita literal:"),
        *[Linea(f"«{cita.texto}»", "cita") for cita in respuesta.citas],
        Linea(f"Página {fragmento.pagina} de: {fragmento.documento}", "tenue"),
        Linea(),
        Linea("✔ la cita aparece literalmente en el fragmento recuperado", "ok"),
        Linea(f"estado: {respuesta.estado} · llamadas al LLM: {respuesta.llamadas_llm}", "tenue"),
    ]


def pantalla_rag_abstencion(con: sqlite3.Connection) -> list[Linea]:
    recuperados = buscar(con, PREGUNTA_SIN_RESPUESTA)
    if not recuperados:
        raise RuntimeError("sin fragmentos: corre python -m asistente.rag.ingesta")
    inventado = Borrador(
        abstenerse=False,
        respuesta="El parqueadero mensual cuesta 45 dólares.",
        citas=[
            Cita(fragmento_id=recuperados[0].id, texto="el parqueadero mensual cuesta 45 dólares")
        ],
    )
    respuesta = responder(con, _guion_rag(inventado, 2), PREGUNTA_SIN_RESPUESTA)
    _exigir(respuesta, "abstencion", "no_verificable")
    return [
        *_comando("python scripts/capturas.py rag-abstencion"),
        Linea("LLM: cliente de guion (no es Gemini). La verificación es real.", "tenue"),
        Linea(),
        Linea(f"Pregunta: {PREGUNTA_SIN_RESPUESTA}", "titulo"),
        Linea(),
        Linea("El guion propone (inventado a propósito):"),
        Linea(f"  {inventado.respuesta}", "tenue"),
        Linea(),
        Linea("verificar() lo rechaza:", "error"),
        *[Linea(f"✘ {p}", "error") for p in verificar(inventado, recuperados)],
        Linea(),
        Linea("Se reintenta una vez; el guion repite y vuelve a fallar.", "tenue"),
        Linea(),
        Linea("Lo que ve el estudiante:"),
        Linea(f"  {respuesta.texto}", "ok"),
        Linea(f"motivo: {respuesta.motivo} · llamadas al LLM: {respuesta.llamadas_llm}", "tenue"),
    ]


# ------------------------------------------------------------------ agente


def _caso_del_agente(con: sqlite3.Connection, identificador: str, titulo: str) -> list[Linea]:
    """Un escenario congelado: cada propuesta del guion, pasada por `verificar_plan`."""
    escenario = next(e for e in cargar_escenarios() if e.id == identificador)
    solicitud = escenario.solicitud
    if solicitud.creditos_max is None or solicitud.periodo is None:
        raise RuntimeError(f"{identificador} no trae periodo y máximo de créditos")
    resultado = planificar(con, cliente_de_guion(escenario.guion), solicitud)
    if resultado.estado != "plan":
        raise RuntimeError(f"{identificador} ya no termina en plan")

    lineas = [Linea(titulo, "titulo"), Linea(f"Pide: {solicitud.texto}")]
    numero = 0
    for accion, paso in zip(escenario.guion, resultado.traza, strict=False):
        if not isinstance(accion, dict) or accion.get("accion") != "proponer":
            continue
        numero += 1
        propuesta: dict[str, Any] = accion["plan"]
        plan = Plan(
            aprobados=solicitud.aprobados,
            creditos_max=solicitud.creditos_max,
            periodo=solicitud.periodo,
            semestres=propuesta["semestres"],
        )
        verificacion = verificar_plan(con, plan)
        if verificacion.valido != paso.ok:
            raise RuntimeError(f"{identificador}: la traza y verificar_plan no coinciden")
        codigos = ", ".join(c.codigo for s in plan.semestres for c in s.cursos)
        lineas.append(Linea(f"Propuesta {numero}: {codigos}"))
        if verificacion.valido:
            lineas.append(Linea("  ✔ verificar_plan: válido; es lo que se muestra", "ok"))
        else:
            lineas.append(Linea("  ✘ verificar_plan: rechazado", "error"))
            lineas += [
                Linea(f"    {m.mensaje.removeprefix(f'{solicitud.periodo}: ')}", "error")
                for m in verificacion.motivos
            ]
    return lineas


def pantalla_agente() -> list[Linea]:
    con = base_de_ejemplo()
    try:
        return [
            *_comando("python scripts/capturas.py agente-plan"),
            Linea("Datos ficticios (EJ…). LLM: cliente de guion (no es Gemini).", "tenue"),
            Linea(),
            *_caso_del_agente(con, "ag-11", "— Curso inventado (ag-11) —"),
            Linea(),
            *_caso_del_agente(con, "ag-06", "— Falta un prerrequisito (ag-06) —"),
        ]
    finally:
        con.close()


# ------------------------------------------------------------------ evaluación

CAMPOS_AGENTE = (
    "llamadas_a_gemini",
    "escenarios",
    "cumplen_lo_esperado",
    "terminan_con_plan_valido",
    "planes_mostrados_que_no_pasan_la_reverificacion",
    "cursos_inventados_atrapados",
)
CAMPOS_RECUPERACION = ("preguntas", "k", "en_top_k", "en_top_1", "mrr")


def _extracto(resumen: dict[str, Any], campos: tuple[str, ...]) -> list[Linea]:
    lineas = [Linea("{")]
    lineas += [Linea(f'  "{c}": {json.dumps(resumen[c])},') for c in campos]
    return [*lineas, Linea("  …", "tenue"), Linea("}")]


def _por_particion() -> str:
    """Aciertos de la corrida de recuperación guardada, separados en dev y test."""
    conjunto = {p.id: p.conjunto for p in cargar_preguntas()}
    ruta = RAIZ / "evals" / "corridas" / "recuperacion-k5.jsonl"
    total = {"dev": 0, "test": 0}
    aciertos = {"dev": 0, "test": 0}
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        registro = json.loads(linea)
        nombre = conjunto[registro["id"]]
        if nombre is None:
            raise RuntimeError(f"{registro['id']} no tiene conjunto")
        total[nombre] += 1
        aciertos[nombre] += registro["puesto"] is not None
    return ", ".join(f"{c} {aciertos[c]}/{total[c]}" for c in total)


def pantalla_evaluacion() -> list[Linea]:
    # Carpeta ignorada por git: la corrida de la captura no toca las guardadas en evals/.
    destino = RAIZ / "datos" / "local" / "capturas"
    shutil.rmtree(destino, ignore_errors=True)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "asistente.evaluacion.agente",
            "--nombre",
            "verif",
            "--corridas",
            str(destino),
        ],
        cwd=RAIZ,
        check=True,
        capture_output=True,
    )
    agente = json.loads((destino / "verif.resumen.json").read_text(encoding="utf-8"))
    ruta = RAIZ / "evals" / "corridas" / "recuperacion-k5.resumen.json"
    recuperacion = json.loads(ruta.read_text(encoding="utf-8"))
    return [
        Linea("$ python -m asistente.evaluacion.agente --nombre verif \\", "comando"),
        Linea("    --corridas datos/local/capturas", "comando"),
        Linea("Mide el bucle y el guion, no a Gemini.", "tenue"),
        *_extracto(agente, CAMPOS_AGENTE),
        Linea(),
        Linea("$ cat evals/corridas/recuperacion-k5.resumen.json", "comando"),
        *_extracto(recuperacion, CAMPOS_RECUPERACION),
        Linea(),
        Linea(f"Top-5 por partición: {_por_particion()}", "titulo"),
        Linea("Test no es limpio: el buscador se ajustó viendo las 30.", "tenue"),
    ]


def pantalla(nombre: str, db: Path = RUTA_DB) -> list[Linea]:
    if nombre == "agente-plan":
        return pantalla_agente()
    if nombre == "evaluacion":
        return pantalla_evaluacion()
    con = conectar(db)
    try:
        if nombre == "rag-respuesta":
            return pantalla_rag_respuesta(con)
        return pantalla_rag_abstencion(con)
    finally:
        con.close()


# ------------------------------------------------------------------ dibujo


def envolver(lineas: list[Linea]) -> list[Linea]:
    """Parte las líneas largas en `COLUMNAS`, conservando la sangría."""
    salida: list[Linea] = []
    for linea in lineas:
        sangria = " " * (len(linea.texto) - len(linea.texto.lstrip()))
        partes = textwrap.wrap(
            linea.texto,
            width=COLUMNAS,
            subsequent_indent=sangria + ("  " if linea.estilo != "normal" else ""),
            break_on_hyphens=False,
        )
        salida += [replace(linea, texto=p) for p in partes] or [replace(linea, texto="")]
    return salida


def dibujar(lineas: list[Linea], destino: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont  # solo hace falta para dibujar

    ruta_fuente = next((f for f in FUENTES if Path(f).exists()), None)
    if ruta_fuente is None:
        raise RuntimeError(f"no hay fuente monoespaciada en: {', '.join(FUENTES)}")
    fuente = ImageFont.truetype(ruta_fuente, TAMANO_LETRA)
    partes = envolver(lineas)
    imagen = Image.new("RGB", (ANCHO, 2 * MARGEN + ALTO_LINEA * len(partes)), FONDO)
    lienzo = ImageDraw.Draw(imagen)
    for i, linea in enumerate(partes):
        y = MARGEN + i * ALTO_LINEA
        if linea.estilo == "cita":
            fin = MARGEN + lienzo.textlength(linea.texto, font=fuente)
            lienzo.rectangle((MARGEN - 8, y - 3, fin + 8, y + ALTO_LINEA - 4), fill=RESALTADO)
        lienzo.text((MARGEN, y), linea.texto, font=fuente, fill=COLORES[linea.estilo])
    destino.parent.mkdir(parents=True, exist_ok=True)
    imagen.quantize(colors=64).save(destino, optimize=True)


# ------------------------------------------------------------------ README


def comprobar(carpeta: Path, readme: Path) -> list[str]:
    """Imágenes sin su comando debajo en el README. Lista vacía = todo bien."""
    texto = readme.read_text(encoding="utf-8")
    problemas: list[str] = []
    for imagen in sorted(carpeta.glob("*.png")):
        marca = f"docs/img/{imagen.name})"
        _, encontrada, despues = texto.partition(marca)
        # Lo que va debajo de esta imagen: hasta la siguiente imagen o el siguiente apartado.
        debajo = re.split(r"!\[|^## ", despues, maxsplit=1, flags=re.MULTILINE)[0]
        comando = rf"scripts/capturas\.py generar {re.escape(imagen.stem)}(?![\w-])"
        if not encontrada or not re.search(comando, debajo):
            problemas.append(
                f"{imagen.name}: falta en el README la imagen con "
                f"`scripts/capturas.py generar {imagen.stem}` debajo"
            )
    return problemas


def _informar(problemas: list[str]) -> int:
    for problema in problemas:
        print(problema, file=sys.stderr)
    return 1 if problemas else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python scripts/capturas.py", description=__doc__)
    parser.add_argument("accion", choices=[*CAPTURAS, "generar", "comprobar"])
    parser.add_argument("capturas", nargs="*", help="con `generar`; por defecto, todas")
    parser.add_argument("--db", type=Path, default=RUTA_DB)
    args = parser.parse_args(argv)

    if args.accion == "comprobar":
        return _informar(comprobar(DIR_IMG, README))
    if args.accion != "generar":
        print("\n".join(linea.texto for linea in envolver(pantalla(args.accion, args.db))))
        return 0

    desconocidas = sorted(set(args.capturas) - set(CAPTURAS))
    if desconocidas:
        parser.error(f"capturas desconocidas: {', '.join(desconocidas)}")
    try:
        for nombre in args.capturas or CAPTURAS:
            dibujar(pantalla(nombre, args.db), DIR_IMG / f"{nombre}.png")
            print(f"docs/img/{nombre}.png")
    except (RuntimeError, sqlite3.Error, subprocess.CalledProcessError) as exc:
        print(f"No se pudo generar: {exc}", file=sys.stderr)
        return 1
    return _informar(comprobar(DIR_IMG, README))


if __name__ == "__main__":
    raise SystemExit(main())
