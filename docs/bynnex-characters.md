# Biblioteca de personajes BYNEX

El reparto oficial del estudio vive en
`app/services/cartoon_animation/characters.py` y usa el mismo motor articulado
que Tiko: no hay un segundo motor ni dependencias nuevas. Cada personaje es una
paleta más un árbol de piezas, así que comparte canales, expresiones, presets de
animación, lip sync y renderizado.

| Preset | Nombre | Rol | Descripción |
|---|---|---|---|
| `bynnex_presenter` | Nexa | presentadora | presentadora chibi con camiseta azul y placa blanca |
| `bynnex_bot` | Byto | mascota | robot flotante con pantalla teal y antena |
| `tiko` | Tiko | referencia | robot azul articulado de referencia |

## Fichas

Cada preset tiene una ficha (`CHARACTER_SHEETS`) que declara su rol,
descripción, expresiones disponibles y animaciones recomendadas. La ficha es la
fuente de verdad del panel y del CLI:

```sh
python -m app.services.cartoon_studio --project storage/cartoon/mi-proyecto \
  validate-character --preset bynnex_presenter
```

La salida incluye `role`, `description`, `expressions`, `animations`
(recomendadas), `canvas`, `origin` y el árbol de piezas. La biblioteca del panel
(`webui/cartoon_studio.py`) lee las mismas fichas, por lo que añadir un personaje
al motor lo hace aparecer en el panel sin tocar la interfaz.

## Estructura

```text
Nexa (bynnex_presenter)
├── left/right leg -> shoe
├── body -> waistband, badge, neck
│   ├── left/right sleeve -> forearm -> hand
│   └── head -> ears, hair -> side locks, eyes -> pupils, brows, blush, mouth

Byto (bynnex_bot)
├── jet
├── body -> vent, neck
│   ├── left/right arm -> hand
│   └── head -> bolts, screen, eyes -> pupils, brows, blush, mouth, antenna -> ball
```

Mismos anclajes de cadera, hombro y cuello que Tiko, de modo que un proyecto
puede cambiar de personaje sin recolocar la escena. Byto no tiene piernas: los
presets que animan piernas (`walk`) simplemente no mueven nada, y el rebote de
`idle` se lee como flotación.

## Expresiones

`expressions.EXPRESSIONS` es el conjunto compartido
(`neutral`, `happy`, `surprised`, `curious`, `sad`, `determined`).
`CHARACTER_EXPRESSIONS` añade acentos propios:

| Personaje | Expresión | Idea |
|---|---|---|
| Nexa | `excited` | boca abierta, rubor y brazo levantado |
| Nexa | `explaining` | cabeza ladeada y brazo señalando |
| Nexa | `thinking` | ceja inclinada, mirada arriba-izquierda |
| Byto | `charging` | ojos casi cerrados, rubor y balanceo |
| Byto | `alarm` | ojos abiertos, antena vibrando y boca abierta |

Las expresiones son desplazamientos de canales, no animaciones completas.
`expression_names(preset)` devuelve el conjunto válido y
`apply_expression(pose, nombre, character=preset)` aplica los desplazamientos.

La validación del manifiesto comprueba la expresión contra el personaje
realmente declarado en la escena: `explaining` funciona con Nexa y se rechaza
con Byto o Tiko, con el mensaje que lista las expresiones válidas.

## Uso en el manifiesto

```json
{
  "animation": {
    "characters": [
      {"id": "nexa", "preset": "bynnex_presenter"},
      {"id": "byto", "preset": "bynnex_bot"}
    ]
  },
  "scenes": [
    {
      "id": "intro",
      "visual": "Nexa saluda",
      "narration": "Hoy probamos tres trucos de edición.",
      "duration": 4,
      "animation": {"background": "studio", "character": "nexa", "expression": "excited"}
    }
  ]
}
```

La paleta se puede sustituir por preset con `palette` (claves de la paleta del
personaje); una clave desconocida falla en la carga en lugar de pintar en
silencio.

## Pruebas

```sh
python -m pytest test/services/test_cartoon_animation_characters.py -v
```

Cubren que los tres presets renderizan de forma determinista, que las fichas
coinciden con el motor, que las expresiones propias se aplican solo al personaje
correcto y que la validación rechaza una expresión de otro personaje.
