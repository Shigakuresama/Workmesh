# Verificación de Workmesh 1.3.1

## Cambios revisados desde 1.3.0

La prueba de directorios separados usa el mismo commit y el mismo entorno, pero un programa cuyo resultado depende de su directorio. Antes se reutilizaba el éxito del primero y se ocultaba el fallo del segundo. Ahora se observa el fallo. También se comprueba el programa resuelto desde la raíz de ejecución y se invalida el resultado si cambia la política local.

Se simulan escrituras concurrentes durante la instalación, la imposibilidad de retirar un respaldo y la reapertura de sesiones descartadas. En dos clones desechables se comprueba que un documento ambiguo o una contradicción que solo existe en el índice de Git impidan confirmar un acuerdo.

### Resultado de la revisión de 1.3.1

El 27 de diciembre de 2026 se comprobó el código de `9c609a9` en directorios temporales. Las tres ejecuciones trataron los avisos de Python como errores. El ZIP de fuentes contenía las 118 rutas de Git y su reconstrucción produjo las mismas seis sumas SHA-256.

| Entorno | Pruebas superadas | Tiempo de la suite |
|---|---:|---:|
| macOS arm64, Python 3.15.2, desde el ZIP | 425 | 106,969 s |
| macOS arm64, Python 3.9.6, desde el ZIP | 425 | 124,544 s |
| Linux, Python 3.13.18, desde Git en un contenedor sin red y sin privilegios | 425 | 61,603 s |

**Análisis profundo en un worktree sin sesión.** Tras las 425 pruebas se añadió una regresión que detectó una pérdida de cobertura en `9c609a9`. Un importador sin commit en un árbol con HEAD separado seguía usando `LegacyQuote` mediante un alias. Al retirar el tipo en otro árbol, el estado veía los archivos pero el análisis profundo omitía la alerta. Ahora ambas lecturas comparten la comprobación del proyecto, el árbol físico, el commit y el estado de la rama. La prueba exige una alerta alta `export-removed`, un árbol analizado y ninguno omitido. Otro control rechaza un proyecto, árbol, rama, identidad de tarea o commit diferentes. Las diez pruebas dirigidas pasaron con ambas correcciones.

**Revisión de Git y de las sesiones.** Se conservó la objeción al hacer rebase en dos worktrees con HEAD separado. Al simular una consulta lenta al historial, el estado indicó cobertura parcial. Se comprobó que un árbol sin sesión sigue mostrando el trabajo sin commit. La protección opcional de borrados reconoció un cambio en un archivo ya versionado de más de 192 KiB y mantuvo el aviso sin bloquear ante una demora de Git. MCP reactivó una sesión al volver a declarar el título tras `SessionEnd`. Un cambio de título conservó el estado de bloqueo y añadir una ruta a una tarea finalizada mantuvo el estado `done`. Tanto `impact` como `inspect` rechazaron una carpeta borrada con elementos aún pendientes en Git.

**Reanudación.** En la primera revisión, sustituir todos los planes resolvía una objeción, pero también la borraba al volver de una pausa. Ahora se distingue la tarea de la vigencia de la evidencia. Se verificó que la objeción sigue visible al reanudar las dos terminales, también cuando la sesión que preguntó ya terminó y otras dos retoman sus planes. Al sustituir el último plan original se libera la consulta y se conservan ambos buzones. En una prueba entre versiones, dos procesos con el mismo cliente cerraron y reabrieron sus sesiones en paralelo. Una objeción anterior a la actualización siguió vigente.

**Inspección antes de retirar código.** Tanto la CLI como MCP rechazaron inspeccionar una carpeta completa. Sobre un archivo de esa carpeta, MCP sí identificó a la sesión que había declarado el directorio. Se probaron por separado carpetas eliminadas con archivos pendientes en Git, directorios de nombre parecido y una copia local de un documento que se había retirado del índice.

**Evidencia de edición.** Dos notificaciones sobre la misma versión de un archivo son insuficientes para atribuir un cambio concurrente. Se comprobaron versiones distintas, cambios de revisión con HEAD separado y un commit en un historial paralelo. Un commit de una línea de trabajo ajena a la revisión de partida ya no da por resuelta la edición local.

**Continuidad y trabajo ajeno.** Las pruebas reproducen objeciones tras guardar, hacer commit o cerrar la sesión que preguntó. Una sesión nueva recibe el estado del desacuerdo sin el texto de la respuesta anterior. También se cubren preguntas sobre cambios sucesivos en una misma API, una sesión inactiva, un archivo pendiente de commit tras cerrar la sesión y ediciones grandes que solo admiten comprobación de huella. La prueba de contención completó 4.000 aperturas con ocho escritores, sin errores y con la integridad de SQLite confirmada.

**Actualización.** En un perfil temporal con dos sesiones de Codex se pasó de `52a88ff` (1.3.0) a `ff0fe90` con una pregunta abierta y un mensaje pendiente. Se conservaron el turno, el buzón, las configuraciones de los tres clientes y ambos cambios de un mismo archivo, uno en el índice y otro sin preparar. Una segunda actualización no requería escrituras. Desinstalar restauró la configuración anterior de Claude byte por byte y reinstalar recuperó la objeción registrada.

En el Mac del piloto se cotejaron los 32 archivos de ejecución y las cuatro copias de la skill con el origen revisado. Los archivos de configuración conservaron sus huellas. Repetir la actualización con el mismo comando indicó cero escrituras. Al invocar otro nombre de ruta para el mismo intérprete de Homebrew, el instalador propuso actualizar el lanzador y su recibo porque conserva la ruta elegida.

**Importaciones.** En el piloto `83187486f9ac`, el filtro corregido admitió 92 rutas más de 11.526 versionadas. El índice ampliado cubrió 5.953 de 5.957 fuentes elegibles. En el [mismo contraste con TypeScript 5.9.3](#reproducción), cada consulta selectiva partió de una caché vacía. En el orden de los cuatro módulos de la prueba se examinaron 390, 431, 208 y 192 fuentes. Tanto la consulta selectiva como la ampliada encontraron las 453 relaciones confirmadas por el compilador (209, 205, 12 y 27) en 620 archivos candidatos legibles. Quedó un candidato sin leer y 13 relaciones adicionales fuera del criterio literal. La cifra mide esta muestra. Los alias sin resolver y los consumidores dinámicos requieren revisión. En otro ensayo, al retirar una exportación, el compilador y Workmesh señalaron los mismos dos consumidores. Tras restaurarla quedaron cero errores.

**Coste de los avisos.** Con [bench_notices.py](../tools/bench_notices.py), Python 3.15.2 y 24 rondas alternando el orden de las versiones, la mediana de un evento previo a editar una ruta nueva fue de 117,39 ms en 1.3.0 y 117,22 ms en 1.3.1. En una ruta compartida fue de 104,88 y 102,65 ms. Cada versión mostró un aviso por la coincidencia repetida y ninguno para las rutas independientes. Las diferencias son pequeñas respecto a la variación observada. Estas mediciones incluyen el arranque de Python y Git. No miden el tiempo de respuesta del modelo.

**Worktrees sin sesiones registradas.** Se midió `PreToolUse` de Codex con `apply_patch` sobre un archivo de la rama principal. En un repositorio temporal se añadieron worktrees con `git worktree add --detach` desde el mismo commit. Cada versión usó un registro privado, un proceso nuevo por evento y el mismo archivo. Tras una ejecución de calentamiento se alternó el orden de las versiones en diez rondas por tamaño. Las cifras corresponden a las medianas locales y no se extrapolan a sesiones activas en todos los árboles.

| Worktrees adicionales | `517cba0` | `9c609a9` |
|---:|---:|---:|
| 0 | 108,65 ms | 111,47 ms |
| 10 | 173,68 ms | 113,52 ms |
| 80 | 639,36 ms | 125,80 ms |

El coste con 80 árboles bajó un 80,3 % al consultar el historial de HEAD separado solo para el árbol local y los que tienen sesiones registradas. Las comprobaciones de cambios en disco siguen sujetas a los límites de la muestra.

**Coste en Git.** En `ff0fe90` se compararon dos perfiles temporales de macOS con Git 2.56.1. Uno tenía Workmesh 1.3.1 instalado y un plan activo sobre el archivo, el otro estaba vacío. En cada repositorio se cambió una línea, se preparó el archivo, se hizo commit en la rama de edición y se integró en `main` con `git merge --ff-only`. Se alternó el orden entre perfiles y se descartaron dos rondas iniciales. Se midió solo el proceso de Git indicado, sin ejecución del cliente de IA. Ambos repositorios terminaron limpios con los 43 commits esperados.

| Operación, 40 muestras por perfil | Mediana sin / con | Percentil 95 sin / con |
|---|---:|---:|
| Commit | 15,971 / 15,862 ms | 17,071 / 16,973 ms |
| Merge de avance rápido | 15,587 / 15,477 ms | 18,419 / 16,410 ms |

La diferencia de medianas fue inferior a 0,12 ms. La variación de la medición impide concluir que Git se haya acelerado. Este ensayo local no mide la espera de CI ni la resolución de conflictos.

**Clientes y portabilidad.** Claude Code entregó el aviso de contrato y la orientación al iniciar una sesión temporal. Su complemento nativo conectó ocho herramientas. Codex descubrió cinco hooks y ocho herramientas nativas. En un perfil nuevo, los hooks requieren confianza. Antigravity validó el paquete y permitió instalarlo y retirarlo. El perfil aislado inició ACP, pero `session/new` devolvió `-32000` sin credenciales. El ensayo portátil intercambió una referencia sintética de macOS a Linux y de vuelta. En ambos sistemas comprobó la limpieza de los recursos temporales. El kit de Windows contenía el mismo programa, sus instrucciones y la huella correcta. `--require-windows` rechazó macOS. La [prueba en Windows nativo](windows.md) sigue pendiente.

## Piloto y mediciones de 1.3.0

27 de diciembre de 2026 UTC. **Instalación local comprobada en macOS.** Se probaron el núcleo y el instalador en Linux. [El ensayo para Windows](windows.md) está preparado y su ejecución nativa queda pendiente. Los ejemplos que escriben archivos, combinan ramas o ejecutan pruebas usaron proyectos temporales. El proyecto piloto se consultó en modo de lectura.

## Qué llega a los agentes y a las personas

- **Ocho procesos, un turno.** Con el ejecutable instalado, cuatro sesiones declararon Codex, dos Claude Code y dos Antigravity en tres directorios de trabajo. Una recibió `ask` y siete `pending`. La respuesta llegó a los siete buzones. Tras una objeción las ocho vieron `contested`. Hubo 96 lecturas simultáneas de prueba y los tres árboles quedaron limpios. Se usaron procesos reales de la CLI con clientes simulados. [Escenario de concurrencia](../tests/test_cli.py).
- **Preguntas y respuestas.** Un commit ajeno a la pregunta no cambia el turno mientras está pendiente. En cambio, si cambian las revisiones de un contrato después de contestar, se pide verificar la respuesta anterior. Al caducar se puede volver a plantear lo que siga abierto. Un cambio de opciones o un plan renovado no oculta una objeción. [Regresiones](../tests/test_decision_lifecycle.py) · [continuidad](../tests/test_continuity.py).
- **Efecto conjunto.** Dos cambios pasaron sus pruebas por separado. Se combinaron sin conflicto textual. Juntos habrían encolado una acción sin confirmación. Con planes libres, 1.3 detectó que había que revisar el comportamiento conjunto mediante `joint-check`. Con una regla explícita también señaló `decision-mismatch`. La prueba de ejemplo falló en la combinación defectuosa y pasó al exigir confirmación. Ninguna acción salió del entorno simulado. [Ejemplo ejecutable](../tools/demo.py) · [casos de detección](../tests/test_joint_checks.py).
- **Procedencia.** En cinco entradas reales de T3 se observaron cuatro canales `web` y uno `mobile`. En la [documentación de T3](https://t3.codes/docs/outside-agents) el canal del mensaje y el tipo de emisor son datos distintos. Se probaron por separado la lectura de metadatos y los eventos simulados, incluido el cambio de interlocutor. Faltan una prueba de la presentación de avisos en la interfaz y un turno completo emitido desde móvil y otro desde escritorio en la misma sesión nueva. No se acredita la identidad de personas ni dispositivos. [Detalles y límites](origins.md).

## Análisis selectivo

El [contraste de importaciones](import-deep.json) se repitió en 1.3 con TypeScript 5.9.3 sobre el commit local `83187486f9ac`. El resultado coincidió íntegramente con el registro anterior. Se cotejaron 618 archivos candidatos legibles y quedó uno sin analizar. Para cuatro módulos, la consulta ampliada encontró 209, 203, 12 y 27 relaciones de importación o reexportación, las 451 observadas por el compilador. Hubo otras 13 aristas fuera del criterio de importación literal. Esas aristas no se clasificaron como aciertos ni como errores. El total cuenta relaciones y un archivo puede intervenir en varias.

El grafo incluyó 5.950 de 5.954 fuentes elegibles. Persisten cuatro inaccesibles, 70 con alguna limitación de lectura o extracción, una lectura solo de interfaz y 24 alias sin resolver. Estas categorías pueden coincidir. El cotejo completo con el compilador y Git, con caché temporal, tardó unos 14 segundos. Solo se ejecutó a petición. Los eventos de edición no ejecutan el compilador ni el índice completo.

En la [muestra pública de 16 parejas de títulos](../tools/bench_intent.py), ocho planteaban diferencias que justificaban revisión y ocho servían de controles. Se invirtió el orden de ambas tareas. La versión 1.2 detectó tres diferencias y produjo una falsa alarma. La 1.3 detectó seis y no avisó en los ocho controles. Tres de las seis fueron pistas privadas para el agente. Siguieron sin detectarse parar o continuar un lote cuando falta una tarifa y guardar únicamente en local frente a sincronizar al guardar. Para esos casos son especialmente útiles las claves de decisión explícitas y una prueba conjunta. Es una muestra pequeña de ejemplos sintéticos. No estima la precisión en cualquier proyecto.

Otros doce escenarios de revisión, separados de la muestra pública, pasaron de tres a seis diferencias detectadas de seis y de tres a cero avisos en seis controles. Se verificaron además nueve formatos de notas y reglas. El material privado no forma parte del paquete. [Criterios para distinguir una pista de un aviso](coordination.md#cuándo-investigar-antes-de-avisar).

## Tiempo y carga

[Comparación interactiva](coordination-performance.html) · [datos y muestras de Git](coordination-benchmark.json) · [prueba de edición](../tools/bench_notices.py) · [prueba de Git](../tests/benchmark.py)

Se usaron macOS arm64, Python 3.15.2 y Git 2.56.1. Los tiempos corresponden al equipo de prueba. La primera comparación enfrentó dos versiones del complemento con procesos nuevos, orden alternado, una ronda de preparación y 16 rondas medidas por versión. El ejecutable anterior se extrajo del paquete 1.2.0 con SHA-256 `90420a2d2a29db04a6791009480934e50cfd6ce5c6cd46a296eefc3927e74565`. Las cifras excluyen al modelo, la consulta del canal de T3 y la verificación ampliada. Se simularon eventos de edición de Codex contra el código fuente. La referencia a la guía incorporada posteriormente solo se muestra en la instalación de usuario.

| Evento de edición | Mediana 1.2 | Mediana 1.3 | Máximo 1.2 | Máximo 1.3 |
|---|---:|---:|---:|---:|
| Archivo sin coincidencias | 102,58 ms | 106,47 ms | 124,33 ms | 133,52 ms |
| Archivo compartido | 92,64 ms | 96,92 ms | 104,43 ms | 117,96 ms |

En cada versión se preparó un aviso para la secuencia de ediciones compartidas. La diferencia de medianas fue de 3,89 y 4,28 ms. No se midió la demora hasta que una persona vio el aviso.

La segunda comparación enfrentó un perfil sin complemento y otro con la instalación final. Se alternó el orden, se descartaron las dos primeras rondas de Git y se verificó la igualdad del árbol final. Se midieron repositorios temporales locales sin CI.

| Operación | Rondas por perfil | Mediana sin / con | Percentil 95 sin / con |
|---|---:|---:|---:|
| Commit | 40 | 15,038 / 14,892 ms | 20,154 / 19,767 ms |
| Merge de avance rápido | 40 | 14,483 / 14,459 ms | 16,771 / 17,066 ms |

Las diferencias son pequeñas frente a la variación observada. No hay evidencia de una aceleración de Git. Workmesh no añade comprobaciones obligatorias a Git. Dos solicitudes de una validación opcional y hermética necesitaron una ejecución al compartir el resultado. [Las pruebas de vigencia](../tests/test_validation.py) cubren cambios en las entradas, resultados fallidos y escrituras concurrentes.

Con el lanzador final se tomaron 12 muestras por evento. El inicio de sesión tuvo mediana de 98,362 ms y el estado rápido de tres árboles de 143,751 ms. En los eventos previos y posteriores de edición de Codex las medianas fueron 104,495 y 115,820 ms. El percentil 95 fue 279,263 y 187,293 ms respectivamente. Con doce muestras el percentil 95 coincide con el máximo. Esas 24 operaciones devolvieron contexto vacío. El ejercicio de impacto de documentación indexó cero fuentes.

## Instalación y sesiones reales

La actualización desde 1.2 conservó tres clientes y un perfil adicional de Antigravity. Las cuatro configuraciones de eventos mantuvieron sus bytes originales. El instalador confirmó integridad y cero escrituras en una segunda simulación. En un perfil desechable se mantuvieron las sesiones, el correo, el caso abierto y su turno durante la actualización. Al desinstalar se recuperaron las configuraciones ajenas byte por byte. El registro local se conserva.

En T3 se comprobó por lectura posterior el registro con `WORKMESH_MCP_SCHEMA=1.3`. Una conversación anterior de Codex recibió un error HTTP 404 al iniciar su conexión MCP. La CLI local conservó el acceso con la misma identidad. Las [instrucciones de recuperación](clients.md#mcp-y-t3) evitan repetir operaciones inciertas.

| Cliente real en macOS | Evidencia observada |
|---|---|
| Codex 0.180.0 | El servidor de la aplicación informó de cinco hooks de Workmesh activos y de confianza, la skill habilitada y cero errores de configuración. Otra extensión conservaba un evento marcado como modificado y se dejó intacto. En un perfil temporal nuevo los cinco hooks de Workmesh aparecieron sin confianza, como se esperaba. |
| Codex en T3 | Una sesión nueva obtuvo identidad, estado 1.3.0 y catálogo actual. No veía la skill en su lista inicial. Tras el ajuste de arranque, otra sesión recibió la ruta, abrió la guía y confirmó `next=review` y el acceso a `workmesh_status`. |
| Claude Code 2.1.358 | Validación estricta y ciclo de sesión en un perfil temporal. El paquete nativo anunció ocho herramientas. El aviso de contrato se recibió junto con las indicaciones en `systemMessage`. En una sesión de T3 con Claude Opus 5.6, perfil Shig, se recibieron el actor y la entrada de la skill. La consulta devolvió 1.3.0. |
| Antigravity 1.6.4 | Validación estricta, instalación y retirada temporales. En un perfil sin credenciales, ACP aceptó `initialize` y rechazó `session/new` con −32000. Una sesión vinculada de T3 con Gemini Pro Orchestrator recibió identidad, skill e indicaciones de revisión y obtuvo el estado 1.3.0. |
| MCP | Las sesiones nuevas de los tres clientes comprobaron las opciones de objeción, reapertura y ramas comunicadas en el catálogo. El [ensayo del SDK de JavaScript](../tools/check_sdk.mjs), versión 1.32.2, invocó las ocho herramientas del ejecutable instalado dentro de un proyecto temporal. |

## Pruebas de distribución y límites

- Desde el ZIP de fuentes se ejecutaron **371 pruebas** con Python 3.15.2 y avisos tratados como errores. Las 323 pruebas de 1.2 siguen presentes. En macOS con Python 3.9.6 y en Linux arm64 con Python 3.13.18 y Git 2.39.5 pasaron las 370 pruebas anteriores al último cambio de arranque y después las 15 de clientes y hooks, incluida la nueva regresión. Linux se ejecutó sin red, sin privilegios y con disco raíz de solo lectura. Ruff comprobó 104 archivos. El validador de skills aceptó la guía. Se comprobaron los dos modos del gráfico a 360 píxeles y la presentación a 390 y 730 píxeles.
- Se extrajo el kit de Windows, se comprobó su huella y se verificó que el archivo `.pyz` coincidiera con el probado. En macOS, `--require-windows` terminó con código 2 y sin emitir un informe de éxito. **No hubo ejecución en Windows.** Faltan las comprobaciones nativas de comandos, permisos y uniones, y las de cada cliente en el equipo de destino. [Guía y resultado exigido](windows.md).
- El mismo programa portátil se ejecutó en macOS con Python 3.15.2, en Linux con Python 3.13.18 y de nuevo en macOS con Python 3.9.6. Se pasó la referencia sintética de un sistema al siguiente por entrada estándar. Ambos receptores confirmaron la coincidencia con el commit reconstruido `bf36483b82cc39eef4c69e9b5f1c0d3e77cf5ee2`. Cada ejecución verificó el perfil temporal, los tres adaptadores con eventos sintéticos, dos clones, dos árboles de trabajo, cuatro sesiones, una pregunta, una objeción, ocho herramientas y la limpieza. Esto acredita [el intercambio puntual](relay.md). El estado de sesiones y las decisiones no se sincronizan entre equipos.
- Los archivos de prueba excluyen datos de sesión, registros privados y materiales aportados por las personas. Se comprueban las rutas y las sumas de los seis archivos al reconstruir desde la entrega. El paquete es local y se mantiene separado del proyecto piloto.

## Cómo repetir la comprobación

Desde una copia de confianza extraída en un entorno POSIX, con Git y Python instalados. Para repetir la comparación de avisos usa la distribución 1.3.0 verificada. El ensayo histórico de intención usa 1.2.0. Los comandos del piloto con TypeScript se describen en [Reproducción](#reproducción).

```sh
python3 -B -W error -m unittest discover -s tests -q
python3 -IBS tools/demo.py
python3 -IBS tools/bench_intent.py /ruta/a/1.2.0/Workmesh/run.py
python3 -IBS tools/bench_intent.py ./run.py
python3 -IBS tools/bench_notices.py /ruta/a/1.3.0/Workmesh/run.py --rounds 24
python3 -IBS tools/check_contention.py --attempts 500
python3 -B tests/benchmark.py --rounds 40 --hooks 12
python3 -IBS tools/pack.py
(cd dist && shasum -a 256 -c SHA256SUMS)
python3 -IBS dist/Probar-Workmesh-1.3.1.pyz
```

[Decisiones y propuestas de los revisores](sources.md#coordinación-entre-equipos-en-la-versión-13) · [Estado y próximos pasos](handoff.md)

---

# Estudio anterior de Workmesh 1.2.0

Los resultados y comandos de esta sección corresponden al paquete anterior.

Pruebas locales del 27 de diciembre de 2026 UTC en macOS arm64 con Git 2.56.1. Las pruebas que alteran Git o los archivos de un proyecto usaron repositorios temporales. En el proyecto real se observaron sesiones, fuentes y referencias locales. No se modificó código de la aplicación. Los perfiles temporales no se mezclaron con el perfil habitual.

## Qué pasó con ocho sesiones

[La prueba de CLI](../tests/test_cli.py) abrió ocho procesos paralelos sobre un repositorio y tres directorios de trabajo. Cuatro sesiones declararon el cliente Codex, dos Claude Code y dos Antigravity. Todas declararon el mismo archivo. Una obtuvo el turno para preguntar y las otras siete vieron que ya había una pregunta. La respuesta de ejemplo llegó a los siete buzones. Después de una objeción, las ocho sesiones obtuvieron `contested` y los tres directorios quedaron limpios. Los clientes de este ejercicio se reprodujeron mediante procesos de la CLI. No se abrieron ocho cuentas de modelos.

- **Carreras y recuperación.** [24 procesos en frío, cierre inesperado de un escritor y commits paralelos](../tests/test_concurrency.py). [Guardados, participantes nuevos, preguntas caducadas y respuestas objetadas](../tests/test_continuity.py). [Ediciones integradas, pendientes, preparadas solo en parte, retiradas o seguidas de otra edición](../tests/test_retirement.py).
- **Efectos funcionales.** [Dos títulos incompatibles sobre una misma acción y claves compartidas](../tests/test_intent.py). Se reprodujo una falsa alarma ante una sección «Regla sustituida». Ahora la referencia pasa a la regla vigente. Si esta discrepa, se avisa con su ruta y línea. Las entradas sin estructura siguen necesitando lectura humana o del agente.
- **Resultado conjunto.** [La demo](../tools/demo.py) reúne en una prueba explícita la función de guardado de un árbol y la de envío del otro. Primero falla pese a que los planes son compatibles. Tras corregir la función de envío pasan las dos comprobaciones. El resultado no se reutiliza porque hay entradas del otro árbol.
- **Canal de los mensajes.** Los metadatos de cinco entradas humanas reales de T3 dieron cuatro `web` y una `mobile`. La proyección se repitió con ambos intérpretes. Tres lecturas puntuales con la CLI real tardaron 271, 209 y 208 ms. En otra prueba venció el plazo anterior de 550 ms. El límite actual es de 700 ms. Esa consulta solo se intenta para una entrada nueva que pueda comprobarse. El [ensayo de hooks](../tests/test_origins.py) simula el cambio de canal, un emisor ambiguo, una respuesta del servidor y varias invocaciones de Antigravity. Falta observar un turno nuevo de extremo a extremo con los dos clientes de T3 tras la instalación. Ningún resultado acredita el nombre de una persona o de un teléfono.

## Diferencia frente a 1.1.0

[Resultados de la comparación histórica](notice-benchmark.json) · [Reproductor](../tools/bench_notices.py)

Se comparó la versión distribuida 1.1.0 con 1.2.0 en dos registros privados temporales y con la misma secuencia de cambios. Hubo un arranque previo por versión, orden alternado y 16 rondas con procesos nuevos. Cada ronda probó un archivo sin coincidencia y otro en el que una segunda sesión iba a trabajar. Las cifras incluyen el arranque de Python y excluyen el análisis ampliado, la lectura de T3 al iniciar un turno y el tiempo del modelo.

| Evento observado | 1.1.0 | 1.2.0 |
|---|---:|---:|
| Avisos del mismo solapamiento al agente | 16 | 1 |
| Avisos preparados para la persona | 0 | 1 |
| Mediana antes de editar un archivo compartido | 82,00 ms | 88,10 ms |
| Mediana antes de editar un archivo sin coincidencia | 81,95 ms | 98,04 ms |

Se cuentan las respuestas del hook. Un aviso destinado a la persona no prueba que el cliente lo haya mostrado ni que se haya leído. Ninguna ronda solicitó un bloqueo de permisos. El complemento sigue sin instalar hooks de Git.

**Git con y sin la instalación de usuario.** Se ejecutaron 40 pares de commits y 40 pares de integraciones de avance rápido, tras dos rondas de calentamiento, con orden alternado en repositorios desechables. Las medianas del commit fueron 18,678 ms sin Workmesh y 19,038 ms con Workmesh. En el avance rápido fueron 18,224 y 18,311 ms, respectivamente. Las diferencias observadas de 0,360 ms y 0,087 ms son pequeñas frente a la variabilidad de esta medición local. No se midió el tiempo de las validaciones obligatorias de SCEAutomation. Las 24 repeticiones de eventos de edición sin información nueva produjeron respuestas vacías. La comprobación opcional y autocontenida de dos sesiones pasó de dos ejecuciones a una. Los datos de esta segunda prueba se incluyen en `git_comparison` del archivo de resultados.

## Entrega y clientes

Pasaron 323 pruebas con avisos tratados como errores tanto en Python 3.15.2 como en Python 3.9.6. Ruff validó reglas y formato de 88 archivos Python. Se validó la skill y el comportamiento del gráfico a 360, 390 y 728 píxeles. La reproducción del paquete se comprueba extrayendo el ZIP de fuentes, volviendo a generarlo junto con los tres paquetes nativos y comparando los cuatro archivos byte a byte.

**Incidencia intermitente.** Una lectura simultánea de buzones falló después de una primera prueba satisfactoria. En una prueba instrumentada de ocho procesos se observaron dos rechazos de permisos sobre el archivo auxiliar de memoria compartida entre 12.000 aperturas. El sistema había retirado su último enlace mientras se verificaba. Se añadió una segunda lectura de metadatos solo ante ese caso y se eliminó una apertura innecesaria del archivo principal. La [prueba de regresión](../tests/test_state.py) comprueba la ausencia, sustitución segura y rechazo de enlaces inesperados. Tras el cambio, la misma prueba instrumentada completó 12.000 aperturas sin errores. La [sonda de carga](../tools/check_contention.py) completó otras 120.000 con Python 3.15 y 12.000 con Python 3.9. Cada ejecución conservó las últimas escrituras de los ocho participantes y devolvió `integrity_check=ok`. Con el lanzador instalado, 12 rondas de lectura desde ocho procesos recuperaron los siete envíos de cada ronda. Al objetar el acuerdo, los ocho procesos vieron la discrepancia.

| Cliente | Qué se comprobó | Alcance |
|---|---|---|
| Codex 0.180.0 | El paquete nativo expuso ocho herramientas y la skill. En el perfil habitual los cinco hooks de Workmesh estaban activos, con confianza y sin errores de configuración. | En el perfil temporal los cinco eventos quedaron pendientes de confianza. Se respetó la decisión del usuario. |
| Claude Code 2.1.358 | Validación estricta del paquete. Inicio y cierre reales con perfil temporal. Ocho herramientas en el paquete nativo. Una sesión real produjo el aviso de versiones de contrato diferentes. | El flujo de prueba entregó `systemMessage` junto con la guía del agente. No se observó un evento visual independiente. |
| Antigravity 1.6.4 | Validación estricta, instalación, descubrimiento y retirada del paquete en un perfil temporal. | Con el perfil vacío, ACP aceptó `initialize` y rechazó `session/new` con −32000. Una sesión vinculada en T3 usa un perfil diferente. |
| MCP y T3 | El SDK oficial de JavaScript 1.32.2 llamó a las ocho herramientas del lanzador instalado. Se comprobaron la respuesta, el canal y la objeción. | El esquema del registro local de T3 se actualizó a 1.2. Una sesión ya abierta puede seguir mostrando las siete herramientas anteriores. |

Dos sesiones nuevas de T3, una de Claude Opus 5.6 con el perfil Shig y otra de Gemini Pro Orchestrator, recibieron identidad del hook y la skill. Ambas confirmaron el esquema de `workmesh_discuss` con objeción, nombre, canal y reapertura. Las dos invocaron con éxito `workmesh_status(limit=1)` y comprobaron la versión 1.2.0 de la CLI. Estas comprobaciones fueron anteriores al ajuste de apertura concurrente de SQLite. Los esquemas y registros se conservaron. En el perfil habitual de Codex, 45 de los 46 eventos ajenos seguían siendo de confianza. Uno de inicio de ECC 2.2.3 ya figuraba modificado. No se cambió su configuración de confianza.

La actualización de usuario mantuvo el lanzador, los tres clientes y un perfil adicional de Antigravity. Los cuatro archivos de configuración de eventos conservaron idéntico contenido. Una segunda simulación de actualización indicó cero escrituras. En el ensayo aislado de actualización desde el archivo de distribución 1.1.0 sobrevivieron dos tareas, una incompatibilidad y su mensaje. Al retirar el complemento se recuperó el archivo de configuración inicial byte por byte. La instalación de usuario sigue en el Mac.

La [guía de instalación](clients.md) explica la activación en cada cliente. [Origen de mensajes](origins.md) detalla la diferencia entre canal, persona y servidor. El entorno Windows vinculado solo se observó en lectura. No se probó allí el complemento ni la captura de cambios sin commit. Los agentes en diferentes equipos pueden contrastar referencias conocidas de Git y una decisión publicada. La entrega del buzón local y la reserva para preguntar se limitan a un mismo registro.

Para repetir las pruebas en la carpeta de fuentes, utiliza los comandos siguientes. La comparación requiere una copia de confianza de 1.1.0 ya extraída. Las sondas nativas requieren las aplicaciones correspondientes.

```sh
python3 -B -W error -m unittest discover -s tests -q
python3 -IBS tools/demo.py
python3 -IBS tools/check_contention.py --attempts 15000
python3 -B tests/benchmark.py --rounds 40 --hooks 12
python3 -IBS tools/bench_notices.py /ruta/a/1.1.0/Workmesh/run.py
python3 -IBS tools/pack.py
python3 -IBS tools/probe_notices.py --claude "$HOME/.local/bin/claude"
python3 -IBS tools/probe_native.py --claude "$HOME/.local/bin/claude" --acp
```

---

# Estudio anterior de Workmesh 1.1.0

Las cifras, el catálogo de siete herramientas y los resultados de clientes que siguen corresponden a esa versión. Los comandos de reproducción deben ejecutarse desde sus fuentes.

Medición local del 27 de diciembre de 2026 UTC con macOS arm64, Git 2.56.1 y Python 3.15.2. El código de la aplicación piloto se mantuvo en `83187486f9ac`. Las pruebas de edición y de integración usaron historiales desechables. [Comparación interactiva](semantic-performance.html) · [Tiempos de Git y hooks](performance.html)

## Qué encuentra la consulta selectiva

Se contrastó el grafo de Workmesh con el árbol de sintaxis que genera TypeScript 5.9.3. La unidad es una pareja de archivo y módulo importado. Un archivo que importa dos módulos puede contar dos veces. Para cada pareja se cotejó la ruta concreta del archivo. Se analizaron 618 archivos candidatos con resultado válido. Un candidato adicional quedó sin lectura o análisis válido. La referencia cubre importaciones y reexportaciones literales en TS y TSX dentro del ámbito permitido.

| Módulo | Referencia de TypeScript | Rápida A | Rápida B | Ampliada |
|---|---:|---:|---:|---:|
| `@sce/db-types` | 209 | 192 | 209 | 209 |
| `@sce/dsm-client` | 203 | 203 | 203 | 203 |
| `@sce/address-intelligence` | 12 | 12 | 12 | 12 |
| `@sce/shared/home-people` | 27 | 27 | 27 | 27 |
| Total en esta muestra | **451** | **434** | **451** | **451** |

Cada [consulta rápida](import-check.json) comenzó desde cero para cada módulo. En la medición A las 17 relaciones que faltaban correspondían a archivos fuera de la muestra inicial. La repetición B, después de afinar la selección de pruebas, encontró las 451. Se usó el mismo commit del proyecto en ambas mediciones. Cambiaron la carga y la versión de desarrollo del complemento, por lo que la diferencia no se puede atribuir a una sola causa. El límite de tiempo hace variable la selección. La [lectura ampliada](import-deep.json) usó un grafo para los cuatro módulos y recuperó todas las relaciones de referencia. Una comprobación adicional de las 13 relaciones fuera de este criterio encontró nueve importaciones en JavaScript y cuatro rutas relativas. En el cliente DSM, una búsqueda de texto daba 212 en vez de 203 por siete rutas excluidas y dos coincidencias sin importación efectiva.

**El proyecto completo sigue teniendo cobertura parcial.** De 5.954 fuentes elegibles, 5.950 se incorporaron al grafo. Cuatro quedaron inaccesibles, 70 tuvieron límites de lectura o extracción y de un archivo TypeScript de gran tamaño se leyó solo la interfaz. Quedaron 24 alias sin resolver. Las cifras de límites pueden solaparse. Estas medidas no acreditan todos los usos dinámicos, los clientes externos, la compatibilidad de tipos ni la ausencia de código vivo.

En otro contraste de patrones del mismo proyecto se contaron 276 registros de rutas en las fuentes de backend seleccionadas y 276 patrones en el índice. De 113 archivos web candidatos, 103 tuvieron alguna señal de llamada. La igualdad del primer total y la presencia de una llamada en el segundo son indicios de alcance. No prueban que cada asociación ruta–consumidor sea correcta.

## Comparación con 1.0.0

[Mediciones completas](semantic-benchmark.json) · [Programa](../tools/semantic_benchmark.py)

Este experimento independiente consulta un único módulo. Compara el ZIP de 1.0.0 con 1.1.0 usando registros separados. Los tiempos comprenden apertura del registro e indexación, excluyen el arranque del intérprete y la presentación. La última columna es la mediana de cinco repeticiones. La consulta rápida se midió solo en frío. El programa comparó la distribución 1.0.0 cuya huella SHA-256 comienza por `19d31d80be5e` con las fuentes finales de 1.1.

| Caso | Hallados | Archivos en frío | Primera lectura | Repetición |
|---|---:|---:|---:|---:|
| Piloto, tipos de base de datos, 1.0 | 0/209 | 589 | 1,321 s | 0,416 s |
| Piloto, 1.1 rápida | 209/209 | 390 | 1,692 s | — |
| Piloto, 1.1 ampliada | 209/209 | 5.950 | 11,781 s | 0,590 s |
| Caso controlado, 1.0 | 2/6 | 750 | 0,108 s | 0,080 s |
| Caso controlado, 1.1 rápida | 6/6 | 192 | 0,202 s | — |
| Caso controlado, 1.1 ampliada | 6/6 | 1.813 | 0,470 s | 0,108 s |

La primera búsqueda de 1.1 invierte más tiempo en resolver relaciones. El tiempo total incluye preparación, Git y construcción del grafo además del presupuesto de análisis. El modo ampliado se solicita bajo demanda. No se ejecuta en cada edición. En el caso controlado hubo cero falsos positivos en cuatro controles. Después de editar un archivo se volvió a analizar uno y desapareció la relación antigua.

La preparación inicial con la CLI instalada y `workmesh index` tardó 10,954 s. Después, la consulta real con `impact --deep` tardó 0,751 s de extremo a extremo. Reutilizó 5.950 entradas sin volver a analizarlas. Los 209 importadores directos se repartieron entre 181 consumidores y 28 pruebas. Incluyendo caminos indirectos y coincidencias locales, el informe contó 1.012 consumidores y 815 pruebas candidatas. Cinco archivos quedaron en el grupo de apoyo. En las dos versiones de desarrollo anteriores había 1.022 y 819 candidatas, respectivamente. Al distinguir archivos auxiliares y coincidencias de otros módulos se redujo el ruido. La terminal sugirió seis pruebas iniciales y no ejecutó ninguna. Elegir un subconjunto sigue sujeto a las reglas del proyecto. La sesión del piloto también comprobó diez worktrees en 2,731 s con `status --deep`. No hubo avisos para ese actor. La lectura de `README.md` en impacto analizó cero archivos de código.

## Pruebas de comportamiento

Pasaron los mismos **229 casos** con Python 3.15.2 (43,665 s) y 3.9.6 (50,607 s) con advertencias tratadas como errores. Ruff comprobó formato y reglas de 74 archivos. El validador de skills aceptó [SKILL.md](../skills/workmesh/SKILL.md).

[La prueba independiente con TypeScript 7.0.2](../tools/check_types.py) partió de cero errores en un proyecto temporal. Retirar una exportación generó dos diagnósticos TS2305. Workmesh señaló los mismos dos archivos, uno a través de reexportaciones. Se respetaron dos controles negativos y restaurar la exportación devolvió el total a cero. El compilador se usa en esta prueba y queda fuera del runtime.

| Caso | Evidencia ejecutada |
|---|---|
| A · Cliente y API | Dos worktrees, cliente móvil esperando `price` y respuesta con `total`, contratos v1 y v2. Se detectaron ambas incompatibilidades, se entregó y confirmó el mensaje. Al adaptar el cliente quedaron cero avisos altos. [Demo ejecutable](../tools/demo.py) |
| B · Duplicación | Funciones equivalentes con distinto nombre en Python y TypeScript, incluso en una biblioteca intacta. Sin avisos al analizar el cuerpo anterior sin cambios. [Impacto](../tests/test_impact.py) |
| C · Refactorización | Exportación retirada, cambio de firma, importador directo y consumidor indirecto. Una modificación interna con interfaz estable no añadió orden obligatorio. [Análisis](../tests/test_analysis.py) |
| D · Árboles y etapas | Cambio de tipo entre ramas y versiones diferentes en el índice y el archivo de trabajo. También se cubrieron eliminación preparada y recreación, rama sin checkout y PR apiladas. [Integración](../tests/test_integration.py) |
| E · Trabajo parcial | Un plan no reclama un cambio ajeno. Se preservan las referencias y documentación al inspeccionar una retirada. Un archivo excesivo, binario, índice en conflicto, manifiesto truncado o Python sin terminar no prueban eliminación. [Señales](../tests/test_signals.py) y [Git](../tests/test_git.py) |
| F · Integración posterior | Al avanzar la base y al hacer rebase se invalidaron fuentes antiguas. Cambiar de rama dejó la sesión anterior fuera de contexto. El informe conservó cambios tras un commit seguido de una nueva edición. [Vigencia](../tests/test_end_to_end.py) |
| Simultaneidad | 24 procesos de hooks iniciados a la vez con formatos de tres clientes en tres worktrees. 24 registros y 24 rutas recuperados, integridad SQLite correcta. Tres pseudoterminales compartieron un solo directorio sin perder identidad. Una de cuatro actualizaciones simultáneas con la misma revisión fue aceptada. [Concurrencia](../tests/test_concurrency.py) |
| Fallos | Se terminó un escritor dentro de una transacción. La lectura conservó el título anterior y otro agente pudo escribir. Los hooks dieron respuesta neutra con una base bloqueada, corrupta o JSON inválido. Un cierre final de Antigravity no reabrió la tarea. [Eventos](../tests/test_hooks.py) |
| Privacidad | Se probaron rutas ignoradas, privadas, enlaces, archivos no residentes, tuberías y texto parecido a credenciales. Las instrucciones de una nota no aparecieron en el contexto del hook. [Fronteras](../tests/test_privacy.py) |
| Verificaciones | Un único ejecutor para solicitudes opcionales equivalentes. Se rechazó la reutilización al cambiar entradas, entorno o configuración, durante la ejecución o durante la lectura del resultado guardado. [Validación](../tests/test_validation.py) |
| Instalación | Idempotencia, desinstalación, preservación de cambios ajenos, enlace de perfil y reversión ante fallo inyectado. Las salidas nativas se reprodujeron con las mismas huellas. [Instalador](../tests/test_setup.py) y [clientes](../tests/test_clients.py) |
| MCP | Siete herramientas invocadas con el SDK oficial JS 1.32.2. Mensaje recibido y confirmado. Diez preguntas de lectura respondidas correctamente en la [evaluación](../tests/evaluation.xml). También se probaron peticiones mal formadas y los dos mecanismos de inicio. [Protocolo](../tests/test_mcp.py) |
| Análisis selectivo | Se probaron alias de módulos, exportaciones encadenadas, cambios del contenido local, datos en caché, código en JSX, comentarios, textos y rutas en distintos worktrees. [Índice](../tests/test_index.py) · [Estabilidad](../tests/test_stability.py) · [Lector](../tests/test_lexer.py) · [Otro árbol](../tests/test_peer_coverage.py) |
| Selección de pruebas | Se comprobaron consumidores con exportaciones rotas, auxiliares de prueba, homónimos entre módulos y una segunda ruta que habría quedado fuera de las primeras 60 sugerencias. Se comprobó también un paquete con ocho consumidores, dos caminos hacia una misma prueba y la selección conjunta de una fuente y su prueba. [Casos](../tests/test_impact.py) |

## Clientes y actualización

| Cliente | Comprobación | Alcance |
|---|---|---|
| Codex CLI 0.180.0 | El perfil habitual tenía la skill activa y los cinco hooks de Workmesh habilitados y de confianza. Los 46 hooks anteriores estaban habilitados y de confianza. Cero errores de configuración. En el perfil temporal se descubrieron siete herramientas del paquete nativo. | Un perfil nuevo siguió mostrando los cinco eventos como `untrusted` hasta la decisión del usuario. Se respetó el registro de confianza. |
| Claude Code 2.1.358 | Validación estricta, inicio y cierre reales en perfiles temporales, con las siete herramientas en el paquete nativo. Una sesión autenticada de Opus 5.6 en el perfil Shiga de T3 recibió identidad y skill automáticamente. La llamada MCP con `deep` coincidió con la CLI en un documento. La sesión quedó cerrada. | El instalador de usuario entrega CLI, hooks y skill. En T3 las herramientas MCP proceden de su registro independiente. |
| Antigravity 1.6.4 | El cliente validó, instaló y retiró el paquete nativo en un perfil temporal. Una sesión autenticada de Gemini Pro en T3 recibió identidad y skill. Otra confirmó `deep` en impacto e inspección y lo invocó en impacto. | El perfil temporal sin autenticar respondió a `initialize` y rechazó `session/new` con −32000. La sesión autenticada comprobada usó el perfil vinculado de T3. |
| T3 | Servidor de entorno bajo demanda. Se actualizó el registro conservando el lanzador y se añadió una marca de versión. Una sesión nueva vio el catálogo actualizado. | Una sesión anterior seguía ofreciendo el esquema antiguo. La [guía de clientes](clients.md) explica la alternativa por terminal y la retirada independiente. |
| MCP | El SDK JS oficial 1.32.2 llamó a las siete herramientas del lanzador instalado. El caso de código resolvió un alias, encontró la prueba a través del consumidor y verificó el aviso de contrato, envío y confirmación. | En una consulta de documentación con `deep`, tanto la CLI como el servidor devolvieron cero archivos indexados y `coverage: null`. |

La actualización real dejó íntegros los tres clientes y un perfil adicional de Antigravity. La comparación byte a byte de los cuatro archivos de hooks no detectó cambios. La segunda actualización simulada indicó cero escrituras. En perfiles temporales, pasar de la distribución 1.0 a 1.1 conservó dos identidades, un desacuerdo de contrato y un mensaje pendiente. La desinstalación de prueba restauró los tres archivos de configuración originales. El perfil personal sigue instalado.

## Coste de trabajar con el complemento

[Gráfico](performance.html) · [Muestras y parámetros](benchmark.json) · [Programa](../tests/benchmark.py)

Dos perfiles de usuario y dos historiales desechables con árboles finales iguales. El orden se alternó en cada ronda. Se descartaron dos rondas de Git y la primera invocación de cada hook. La medición incluye el arranque del proceso local. P95 indica el percentil 95 de la muestra. Los repositorios temporales no ejecutaron la validación del producto.

| Operación | Muestras | Mediana en ms | P95 en ms |
|---|---:|---:|---:|
| Commit sin instalar | 50 | 15,345 | 24,591 |
| Commit con Workmesh | 50 | 15,416 | 23,805 |
| Merge rápido sin instalar | 50 | 15,070 | 16,290 |
| Merge rápido con Workmesh | 50 | 15,010 | 17,595 |
| Inicio de sesión | 24 | 89,076 | 90,731 |
| Prompt de Claude | 24 | 89,992 | 100,096 |
| Antes de editar | 24 | 96,252 | 105,282 |
| Después de editar | 24 | 106,584 | 108,061 |
| Invocación de Antigravity | 24 | 89,325 | 92,869 |
| Vista rápida de tres árboles | 24 | 136,882 | 154,200 |
| Impacto de documentación | 24 | 98,697 | 100,414 |
| Impacto de lógica | 24 | 153,913 | 168,892 |

Las variaciones de las medianas de Git (+0,071 y −0,060 ms) caben en la dispersión observada. Workmesh no instala hooks de Git. El coste medible corresponde sobre todo a los eventos del cliente. Las 48 respuestas repetidas de edición quedaron vacías al no haber nueva evidencia. En el ensayo de dos peticiones equivalentes de una validación opcional se pasó de dos ejecuciones a una.

En una microprueba del detector de declaraciones de pruebas sin nombre convencional, 4.000 saltos de línea pasaron de 87,2 ms en una observación a 0,093 ms de media en cinco repeticiones. Con 128.000 saltos de línea el promedio fue de 3,018 ms. Se limitó a la misma línea la comprobación de sangría. Este tiempo mide solo el patrón de detección.

## Reproducción

Ejecuta desde la raíz de la distribución. La suite y la demo funcionan sin conexión. Las sondas de clientes, TypeScript y el SDK requieren instalaciones existentes. El comparador acepta opcionalmente `--baseline RUTA_AL_ZIP_1.0.0` y verifica su huella antes de abrirlo.

```sh
python3 -B -W error -m unittest discover -s tests
python3 -IBS tools/demo.py
python3 -IBS tools/semantic_benchmark.py --runs 5
python3 -B tests/benchmark.py --rounds 50 --hooks 24
python3 -IBS tools/check_types.py "$(command -v tsc)"
python3 -IBS tools/probe_native.py --claude "$HOME/.local/bin/claude" --acp
python3 -IBS tools/client_probe.py /ruta/al/proyecto
node tools/check_sdk.mjs /ruta/a/node_modules/@modelcontextprotocol/sdk "$HOME/.local/bin/workmesh"
```

Para repetir la comparación con el compilador, usa un checkout sin cambios en las fuentes y una copia oficial de `typescript.js` de TypeScript 5.9.3. El programa verifica su huella y toma los textos de Git. Envía los datos al proceso local en memoria y guarda solo las cantidades. Cambia los módulos para otro proyecto.

```sh
proyecto=/ruta/al/piloto
comparar() {
  python3 -IBS tools/check_imports.py --project "$proyecto" \
    --typescript "$proyecto/node_modules/typescript/lib/typescript.js" \
    --target packages/db-types/src/database.types.ts @sce/db-types \
    --target packages/dsm-client/src/index.ts @sce/dsm-client \
    --target packages/address-intelligence/src/index.ts @sce/address-intelligence \
    --target packages/shared/src/home-people.ts @sce/shared/home-people "$@"
}
comparar
comparar --deep
python3 -IBS tools/semantic_benchmark.py --runs 5 --pilot "$proyecto" \
  --module packages/db-types/src/database.types.ts --specifier @sce/db-types
```

[Guía operativa](guide.md) · [Limitaciones y siguientes pasos](handoff.md) · [Fuentes y decisiones](sources.md)
