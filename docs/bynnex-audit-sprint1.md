# BYNEX AI Content Factory — Auditoría y Sprint 1

Fecha: 2026-12-03 · Rama: `feature/2d-cartoon-studio` · Equipo: Ryzen 5 5500U,
12 GB RAM, sin GPU dedicada, Windows 11.

Este documento es el **entregable de la fase inicial y del Sprint 1**. Solo se
marca como *verificado* lo que se ejecutó en este equipo; todo lo demás se
declara como no verificado. No se incluyen porcentajes inventados.

---

## 1. Estado del repositorio

| Elemento | Estado verificado | Evidencia |
|---|---|---|
| Rama | `feature/2d-cartoon-studio` (no `main`) | `git branch --show-current` |
| Cambios sin confirmar | Estilos de subtítulo (Sprint 9) en `cartoon_studio*`, `video_project`, panel y pruebas | `git diff --stat` |
| `local-voice/` | Grabaciones, perfiles y pesos **no versionados** tras añadir `/local-voice/` a `.gitignore` | `git check-ignore -v` |
| `storage/` | Ignorado; `storage/cartoon/` vacío, `storage/personal_studio/` con voces, avatares, proyectos, exportaciones | `ls storage/*` |
| Pruebas tocadas | 80 pruebas de cartoon/subtítulos/estudio/caché en verde | `pytest` (ver §5) |

**Riesgo P0 corregido:** `local-voice/` no estaba en `.gitignore`. Contiene
`Voz segunda prueba.m4a`, `audio/bynex_prueba_es.wav`, MeloTTS, OpenVoice y
`checkpoints_v2`. `git status` la listaba como carpeta sin seguimiento, es decir,
un `git add .` habría publicado datos biométricos y modelos. Ahora está ignorada
y `git ls-files local-voice` no devuelve nada.

---

## 2. Matriz de funcionalidades

Estados: **Implementada**, **Parcial**, **Ausente**, **No verificable**.

### 2.1 Plataforma base

| Funcionalidad | Estado actual | Evidencia | Qué falta | Prioridad |
|---|---|---|---|---|
| Sección "Generar video" | Implementada | `webui/Main.py`, pruebas existentes del proyecto | — | — |
| Sección "Cartoon Studio 2D" | Implementada | `webui/cartoon_studio.py`, `app/services/cartoon_studio.py` | — | — |
| Sección "BYNEX AI Personal Studio" | Implementada | `webui/personal_studio.py`, `app/services/personal_studio/` | — | — |
| Caché de materiales con desfase de reloj | Implementada | `9b82b4e`, `test_material_cache.py::test_slightly_future_timestamp_is_not_a_clock_rollback` | — | — |
| Recuperación de trabajos interrumpidos (Cartoon) | Implementada | `cartoon_studio_jobs.py` | — | — |
| Recuperación de trabajos interrumpidos (Personal Studio) | Implementada, sin prueba | `jobs.StudioJobManager._recover` | Prueba de regresión añadida en Sprint 1 | P0 |
| Codificación UTF-8 en Windows | Implementada | `test_console_encoding.py`, `test_locale_encoding.py` | — | — |

### 2.2 Control de costos y privacidad

| Funcionalidad | Estado actual | Evidencia | Qué falta | Prioridad |
|---|---|---|---|---|
| Bloqueo de proveedores remotos por defecto (voz) | Implementada en Sprint 1 | `engines.resolve_engine(..., allow_remote=False)`, prueba nueva | — | P0 |
| Mostrar motor e Internet antes de generar | Implementada en Sprint 1 | `webui/personal_studio.py` bloque "Generar" | — | P0 |
| Autorización explícita del motor remoto por proyecto | Implementada en Sprint 1 | campo `allow_remote` en `studio.PROJECT_DEFAULTS` | — | P0 |
| Diferenciar costo local/remoto | Implementada en Sprint 1 | `engines.engine_cost`, `test_cost_separates_local_from_remote` | — | — |
| Presupuesto externo configurable (0 por defecto) | Implementada en Sprint 1 | `cost_policy.external_budget_usd`, `test/services/test_cost_policy.py` | — | P0 |
| Registro auditable de autorizaciones remotas | Implementada en Sprint 1 | `storage/cost/remote-authorizations.jsonl`, `test_authorized_remote_endpoint_is_recorded` | — | P1 |
| Consentimiento de voz/imagen | Implementada | `security.build_consent` / `require_consent` | — | — |
| Exportación bloqueada sin aprobación | Implementada | `studio.export`, `approval_state` | — | — |
| `local-voice/` fuera de Git | Implementada en Sprint 1 | `.gitignore` | — | P0 |
| Endpoint de imágenes no local en Cartoon | Implementada en Sprint 1 | `cartoon_studio.ensure_image_generation_authorized`, `image_cost_summary`, panel y CLI | — | P0 |

### 2.3 Cartoon Studio y animación 2D

| Funcionalidad | Estado actual | Evidencia | Qué falta | Prioridad |
|---|---|---|---|---|
| Storyboard y prompts sin red | Implementada | `storyboard` CLI, `test_cartoon_studio.py` | — | — |
| Render articulado con rig, keyframes, timeline | Implementada | `cartoon_animation/{rig,keyframes,timeline,compositor,renderer}.py` | — | — |
| Personaje de referencia `tiko` | Implementada | `characters.py` | — | — |
| Personajes oficiales BYNEX (humano chibi y mascota robot) | **Ausente** | Solo existe `tiko` | Biblioteca de personajes, fichas, expresiones, poses (Sprint 2) | P1 |
| Expresiones faciales | Parcial | `expressions.py` (5 expresiones genéricas) | Set específico por personaje | P1 |
| Animaciones integradas | Implementada | `presets.py` (idle, blink, talk, wave, walk, jump, happy, surprised, head_tilt, pick_up, point, water_plant, celebrate) | Conversación entre personajes | P2 |
| Sincronización labial | Implementada por amplitud | `lip_sync.py` | Fonemas/visemas (Sprint 4); no declarar precisión fonética | P2 |
| Subtítulos: fuente, color, contorno, posición | Implementada (sin confirmar) | diff de Sprint 9 + `test_video_project_subtitles.py` | Confirmación visual y commit | P1 |
| Generación desde guion → escenas | **Ausente** | Solo storyboard manual en JSON | Sprint 10 | P2 |

### 2.4 Personal Studio

| Funcionalidad | Estado actual | Evidencia | Qué falta | Prioridad |
|---|---|---|---|---|
| Perfil de voz con consentimiento y borrado | Implementada | `voice_profiles.py`, `test_personal_studio_voice_profiles.py` | — | — |
| Motor local MeloTTS + OpenVoice en proceso hijo | Implementada | `engines.py`, `voice_worker.py`, auditoría previa | — | — |
| 7 modos de producción y composición FFmpeg | Implementada | `studio.py`, `visuals.py`, `compose.py` | — | — |
| Avatares desde foto (encuadre, calidad) | Implementada sin recorte de fondo | `avatars.py` | Segmentación local (Sprint 6) | P2 |
| Cola secuencial y cancelación | Implementada | `jobs.py`, `test_personal_studio_studio.py` | — | — |
| Metadatos y divulgación de contenido sintético | Implementada | `social.py`, `diagnostics.py` | — | — |
| Publicación en redes | **Ausente** (solo preparación y aprobación) | `export` escribe `publication.json` con `auto_publish: false` | Sprint 12 | P2 |
| Calendario publicitario 84 días | **Parcial** | `marketing/presets/` (sin integrar al panel) | Sprint 11 | P2 |

### 2.5 Rendimiento (no verificado en esta sesión)

| Funcionalidad | Estado | Evidencia |
|---|---|---|
| Perfiles de calidad 480p/720p/1080p | Implementados; 1080p marcado sin medir | `presets.QUALITY_PROFILES`, `diagnostics.capabilities` |
| Medición de RAM/tiempo por perfil | No verificable hoy | Requiere ejecución de render real (Sprint 14) |

---

## 3. Sprint 1 — Estabilidad, seguridad y control de gastos

### Implementado en esta entrega

1. **`.gitignore`: `/local-voice/`.**
   Protege grabaciones, perfiles biométricos, MeloTTS, OpenVoice y
   `checkpoints_v2`. Verificado con `git check-ignore` y `git ls-files`.

2. **Modo local gratuito por defecto en la voz.**
   - `engines.resolve_engine(requested, profile, allow_remote=False)` ya no cae
     a Edge TTS cuando falta el motor local: lanza un error explicativo.
   - `engines.synthesize(..., allow_remote=False)` propaga la política, de modo
     que la cola y el CLI no pueden cambiar de proveedor en silencio.
   - `engines.engine_cost()` distingue costo local confirmado (0 USD) de costo
     remoto no facturado (`confirmed_usd = None`), sin inventar cifras.
   - `studio.PROJECT_DEFAULTS["allow_remote"] = False` y validación booleana en
     `normalize_project`; el proyecto guarda la autorización y la narración
     registra `remote_authorized` y `cost`.

3. **El panel muestra el motor antes de generar.**
   `webui/personal_studio.py` indica si se usará MeloTTS+OpenVoice (local, sin
   Internet) o Edge TTS (remoto, Internet, texto a Microsoft), y explica qué
   hacer cuando no hay motor local. El formulario incluye la casilla de
   autorización con su consecuencia explícita.

4. **Pruebas de regresión nuevas.**
   `test/services/test_personal_studio_engine_policy.py` (7 casos):
   selección local, rechazo del salto silencioso, uso remoto solo con
   autorización, rechazo de motor explícito remoto sin permiso, motor
   desconocido y clasificación de costo, más la recuperación de un trabajo
   `running` tras reinicio (queda `failed`/`interrumpido`, nunca `completed`).

### Cambio de comportamiento declarado

Un proyecto creado antes de este cambio que dependía de que `auto` cayera a
Edge TTS ahora fallará con un mensaje claro hasta que el usuario marque
"Autorizar Edge TTS". Es intencional: es exactamente el salto silencioso que el
encargo prohíbe.

5. **Cierre del control de gastos en imágenes (iteración final del Sprint 1).**
   - `app/services/cost_policy.py` clasifica el endpoint configurado como
     `local`, `remote` o `unknown`. Solo el loopback y los rangos privados son
     locales; **cualquier nombre de host no verificable se trata como remoto**,
     nunca como local. `unknown` queda para valores sin host utilizable, que
     también se rechazan.
   - `external_budget_usd` (nuevo en `config.example.toml`, por defecto `0.0`)
     bloquea todo endpoint remoto. Un valor inválido, negativo, `NaN` o
     infinito bloquea el gasto en lugar de habilitarlo.
   - `cartoon_studio.generate_scene_images` llama a
     `ensure_image_generation_authorized` **antes** del primer frame: un
     endpoint remoto sin autorización o con presupuesto 0 falla sin tocar la
     red. El costo remoto se declara desconocido (`confirmed_usd = None`).
   - La autorización es por render, no persistente: el panel muestra la
     clasificación del endpoint y una casilla explícita; el CLI usa
     `--allow-remote-images`. No entra en la identidad de contenido, así que
     autorizar o no autorizar no invalida una aprobación existente.
   - Cada autorización remota efectiva se anexa a
     `storage/cost/remote-authorizations.jsonl` con endpoint, presupuesto y
     marca de tiempo.

### Correcciones encontradas al revalidar

- **Regresión de pruebas (corregida).** El preflight de gasto hacía fallar 3
  pruebas de `TestCartoonImages` que no configuraban endpoint. Se ajustaron
  para declarar un endpoint local explícito (`127.0.0.1`), que no requiere
  autorización y sigue sin red.
- **Fallo de diseño (corregido).** `classify_endpoint` devolvía `unknown` para
  cualquier nombre de host, de modo que `https://api.openai.com/v1` quedaba
  rechazado *siempre* y la ruta de autorización con presupuesto era
  inalcanzable. Ahora un host no verificable es `remote`, que sigue bloqueado
  por defecto pero puede autorizarse explícitamente.
- `allow_remote` en los proyectos existentes se lee como `False` por el valor
  por defecto, sin migración destructiva.

### Criterio de aceptación del Sprint 1

> Ninguna función de generación puede iniciar una operación de pago sin
> consentimiento explícito.

Cumplido. El motor de voz exige autorización por proyecto y el endpoint de
imágenes de Cartoon Studio exige autorización por render **además** de un
presupuesto externo mayor que cero. No hay proveedores de pago conectados y el
valor por defecto de `external_budget_usd` es `0.0`.

Alcance de la verificación: se probó el bloqueo y la autorización con el
cliente HTTP simulado, sin red. No se ejecutó una generación real de imágenes
ni una síntesis de voz, por lo que el gasto real y la calidad de salida no se
declaran verificados.

---

## 4. Próximos pasos priorizados

1. Sprint 1 cerrado en código y pruebas locales; queda pendiente tu revisión y
   la decisión de commitear.
2. **Sprint 2 (P1) implementado:** biblioteca de personajes BYNEX sobre el motor
   existente, sin un segundo motor. `bynnex_presenter` (Nexa, presentadora
   chibi) y `bynnex_bot` (Byto, mascota flotante), fichas en `CHARACTER_SHEETS`,
   expresiones propias por personaje (`excited`/`explaining`/`thinking`,
   `charging`/`alarm`), validación contra el personaje de la escena, panel y
   `validate-character` actualizados, documentación en
   [bynnex-characters.md](bynnex-characters.md) y 17 pruebas nuevas en
   `test/services/test_cartoon_animation_characters.py`.
3. **Sprint 9 (P1):** confirmar y commitear el trabajo de subtítulos ya
   presente en el árbol.
4. Sprints 3–8, 10–15 en el orden y con las dependencias del plan maestro.

---

## 5. Pruebas ejecutadas

Ejecutado el 2026-12-03 en este equipo, sin red y con el cliente HTTP simulado:

```
.venv/Scripts/python.exe -m pytest \
  test/services/test_cartoon_studio.py \
  test/services/test_cost_policy.py \
  test/services/test_video_project_subtitles.py \
  test/services/test_personal_studio_studio.py \
  test/services/test_personal_studio_security.py \
  test/services/test_personal_studio_engine_policy.py \
  test/services/test_material_cache.py \
  test/services/test_cartoon_animation_integration.py -q
→ 117 passed, 28 subtests passed
```

Estado intermedio antes de la corrección: 3 fallos en `TestCartoonImages` por el
preflight de gasto sin endpoint configurado. Corregidos; el número anterior ya
los incluye en verde.

Cubierto por `test/services/test_cost_policy.py`:
clasificación local/remoto/desconocido, presupuesto por defecto 0, presupuesto
inválido que bloquea, bloqueo de endpoint remoto antes de cualquier frame,
lista blanca del endpoint local, registro auditable anexado, y que la cola de
render conserva o rechaza el flag `allow_remote_images`.

No se ejecutó la suite completa de `test/services` en esta sesión: la ejecución
excedió el tiempo disponible del entorno. Las suites afectadas por estos cambios
sí se ejecutaron completas.

No se ejecutó un render real de video ni una síntesis de voz en esta sesión, por
lo que el rendimiento y la salida visual/audio no se declaran verificados.
