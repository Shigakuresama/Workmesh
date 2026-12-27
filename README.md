# Workmesh 1.3.1

Coordinación local entre Codex, Claude Code y Antigravity para proyectos Git. Si alguien cambia un endpoint en otra rama, Workmesh puede avisar al agente que edita la pantalla que lo consume antes de que ninguno haga commit.

**Uso diario.** Abre tu proyecto en los clientes que prefieras. Cuando los hooks están activos, cada sesión obtiene su propia identidad. La skill orienta al agente para declarar el objetivo, consultar avisos y coordinar un contrato cuando hace falta. Puedes seguir trabajando si el registro falla. Workmesh no instala hooks de Git, no modifica los archivos de la aplicación, no hace merge y no hace llamadas a modelos.

## Dos personas y varias terminales

Dos terminales de Codex pueden trabajar en el mismo directorio. Workmesh distingue las conversaciones y ofrece un aviso al coincidir en un archivo o plantear versiones distintas de un contrato. El agente debe comprobar el cambio y explicar qué puede continuar. Si de verdad hace falta elegir, una sola sesión recibe el turno para preguntar. La respuesta vuelve a las sesiones afectadas mediante el buzón local.

Si las dos personas entran al mismo servidor desde dispositivos distintos, la coordinación local depende de que los agentes usen el mismo registro y el mismo repositorio Git. Si cada uno ejecuta el agente en su propio equipo, las vistas son independientes. Workmesh puede comparar una rama comunicada con las referencias locales disponibles y [comprobar una regla entre dos copias](docs/relay.md) sin enviar historiales.

En T3, el agente puede distinguir si una entrada llegó por móvil o web cuando existe evidencia suficiente. El nombre es opcional y declarado. Dos personas en una misma conversación pueden cambiar de canal. [Origen de mensajes y equipos vinculados](docs/origins.md) · [Ejemplos de avisos y discrepancias](docs/coordination.md) · [Medición de avisos y tiempos](docs/coordination-performance.html).

**Análisis selectivo.** Los indicios débiles los revisa el agente. Ante una incompatibilidad concreta, debe informar qué se solapa y qué continuará. `status --deep` busca consumidores, pruebas que conectan tareas y reglas que afecten al cambio. [Cuándo avisar](docs/coordination.md#cuándo-investigar-antes-de-avisar) · [Qué quedó verificado](docs/verification.md).

**Windows.** Para probarlo sin instalarlo en tu cuenta, extrae `workmesh-windows-check-1.3.1.zip` y abre `LEEME.txt`. El ensayo usa un perfil temporal y comprueba su propia limpieza. La [guía de Windows](docs/windows.md) detalla qué falta verificar en el equipo real.

## Verlo funcionar

Desde esta carpeta, con Git y Python 3.9 o posterior en un sistema POSIX, ejecuta la demo. La prueba reproduce eventos de dos sesiones de Codex en el mismo directorio. Después contrasta dos planes de guardado en archivos distintos y comprueba una transición de API con el servidor MCP local en dos worktrees temporales. Funciona sin cuentas ni claves.

```sh
python3 -IBS tools/demo.py
```

En el segundo ejemplo, los planes ya coinciden y la prueba conjunta aún detecta que guardar envía un pedido por error. Tras corregir el servidor temporal, la prueba verifica el borrador y el envío confirmado. [Cómo comprobar la resolución](docs/coordination.md#comprobar-la-resolución).

En el tercer ejemplo, la pantalla espera `price` y el servidor ofrece `total`. El consumidor recibe un mensaje, actualiza el campo y adopta la versión del contrato del proveedor. La última consulta debe mostrar cero avisos altos y recomendar `mobile/Card.test.ts`. Los archivos de ejemplo se descartan al terminar.

## Instalar una vez en tu usuario

```sh
python3 -IBS setup.py install --dry-run
python3 -IBS setup.py install
python3 -IBS setup.py status
```

En T3 con un perfil de Antigravity vinculado usa `python3 -IBS setup.py install --linked-antigravity`. Si ya está instalado, usa `update` en lugar de `install`. El instalador respeta los demás hooks. Las versiones de la aplicación y las skills quedan en tu cuenta, fuera de los repositorios.

**Codex requiere revisar los comandos nuevos en `/hooks`.** Selecciona únicamente las cinco entradas de Workmesh si confías en ellas. Inicia una sesión nueva. La herramienta de línea de comandos y MCP se pueden usar aunque los hooks estén pendientes. [Cómo verifica Codex la confianza de los hooks](https://developers.openai.com/codex/hooks/).

Si elegiste la instalación de usuario, omite los paquetes nativos alternativos. Evitarás recibir los eventos dos veces. Para configurar T3, consultar versiones, instalar un solo cliente o desinstalar, sigue la [guía de clientes](docs/clients.md).

## Qué está pasando en este proyecto

Desde cualquier checkout del proyecto, con `~/.local/bin` en el PATH, ejecuta lo que necesites.

```sh
workmesh doctor
workmesh status
workmesh status --deep
workmesh impact web/src/Card.tsx
workmesh impact lib/orders.ts --deep
workmesh inspect lib/orders.ts --symbol Order --deep
```

**Análisis selectivo.** Los cambios de documentación, texto y estilos evitan el índice de código en `impact`. Para el resto, la consulta rápida prioriza archivos relacionados. Usa `--deep` cuando cambie un contrato o una biblioteca compartida. La terminal muestra ejemplos de las cadenas afectadas, pruebas candidatas y qué quedó sin leer. `workmesh index` permite adelantar la lectura ampliada una vez o continuar si quedan archivos pendientes. Las siguientes consultas reutilizan las firmas vigentes. [Cómo decidir cuándo ampliar](docs/guide.md#cómo-ampliar-el-análisis).

El informe distingue sesiones registradas, archivos observados sin autor y relaciones inferidas. Una cobertura parcial o un consumidor externo desconocido exige revisar la fuente antes de borrar o integrar. Para tareas sensibles puedes apagar la coordinación automática de ese proyecto con `printf '%s' '{"enabled":false}' | workmesh config`.

## Guías y evidencia

- [Uso, dos terminales, ejemplos, validaciones y recuperación](docs/guide.md)
- [Clientes, instalación, actualización y retirada](docs/clients.md)
- [Arquitectura, límites y decisiones](docs/architecture.md)
- [Pruebas y resultados medidos](docs/verification.md) · [cobertura del análisis](docs/semantic-performance.html) · [muestras del piloto](docs/semantic-benchmark.json)
- [Comparativa de 1.2 y 1.3](docs/coordination-performance.html) · [mediciones de edición, commits y merges](docs/coordination-benchmark.json) · [primera medición](docs/performance.html)
- [Auditoría, fuentes y contraste técnico](docs/sources.md)
- [Estado de entrega y siguientes mejoras](docs/handoff.md)

## Construcción reproducible

El núcleo usa la biblioteca estándar. El comprobador opcional de interoperabilidad utiliza una instalación externa del SDK de MCP. Los programas de prueba funcionan en repositorios desechables. El generador produce los ZIP y un listado SHA-256 en `dist/`.

```sh
python3 -B -W error -m unittest discover -s tests
python3 -IBS tools/pack.py
```

La distribución requiere Git moderno con `worktree list --porcelain -z` y `rev-parse --path-format=absolute`. Se comprobó el núcleo y el instalador en macOS y Linux. El [ensayo portátil de Windows](docs/windows.md) requiere Python 3.13 o posterior. La verificación nativa en Windows sigue pendiente.
