# Uso de Workmesh

Si dos personas comparten un equipo, consulta [cómo distinguir las sesiones y resolver una discrepancia](coordination.md). La coordinación ordinaria se produce al recibir eventos de los agentes. Los comandos siguientes también sirven para probarla manualmente.

Si cada persona entra por un dispositivo distinto, comprueba primero [el origen del mensaje y el registro que observa cada equipo](origins.md). `workmesh doctor` muestra el identificador breve de ese registro. La relación con una rama de otro equipo puede verificarse parcialmente con `workmesh status --peer-branch feature/orders`. El nombre de una rama no demuestra que alguien tenga cambios locales.

Si hay planes incompatibles, comprueba las reglas existentes con `workmesh status --topic "order submission"`. La consulta puede encontrar claves como `order.submit`. Antes de preguntar, sigue el [procedimiento para decisiones y objeciones](coordination.md#cuando-ya-existe-una-regla-o-alguien-discrepa).

## Dos terminales

Trabaja desde dos terminales del mismo repo, incluso si usan ramas y directorios distintos. Sustituye las rutas por las tuyas. Estos ejemplos declaran intención y no editan archivos. Un agente con hook debe utilizar su propio `--actor ID` en lugar de inventar una identidad.

Si una terminal hereda identificadores de varios clientes, indica `--actor ID` o selecciona `--client codex`, `--client claude` o `--client antigravity` antes del comando. Así un cliente anidado no puede cerrar el plan de otro por error. En una terminal sin hooks, usa `--session` con un nombre distinto por tarea.

En la primera terminal, declara el proveedor.

```sh
workmesh --session api plan "Evolucionar respuesta de pedidos" server/orders.py --provide orders=v2
```

En la segunda, declara el consumidor. Consulta la evidencia antes de editar.

```sh
workmesh --session mobile plan "Mostrar el importe" mobile/OrderView.swift --use orders=v1
workmesh --session mobile status
```

La segunda declaración incluye `contract-mismatch` y la identidad de la otra sesión. Quien tenga el contrato debe comparar la implementación, mantener compatibilidad durante la transición o coordinar la actualización del cliente. Usa los identificadores que devuelva el comando.

```sh
workmesh --session mobile send ID_DE_API "Mantener price hasta actualizar el móvil"
workmesh --session api inbox
workmesh --session api ack ID_DEL_MENSAJE
workmesh --session api update --propose orders.rollout=dual
```

Cuando exista una decisión confirmada, vincúlala al documento o archivo que la respalda. Si la fuente cambia, Workmesh deja de usarla para detectar contradicciones.

```sh
workmesh --session api update --decide orders.rollout=dual --source docs/orders.md
workmesh --session mobile update --use orders=v2
workmesh --session mobile status --deep
workmesh --session mobile finish
workmesh --session api finish
```

El cambio de versión declarado debe reflejar el trabajo real. No elimina una incompatibilidad que siga visible en el código. Para probar el caso completo sin tocar tu proyecto, usa `python3 -IBS tools/demo.py` desde la distribución.

## Cómo interpretar el informe

| Señal | Evidencia | Respuesta proporcionada |
|---|---|---|
| Actividad confirmada | Evento reciente de cliente o declaración intencional | Revisar coincidencias concretas y seguir con el resto |
| Edición registrada | Herramienta de edición informada y huella actual comprobable | Releer antes de editar y delimitar el fragmento |
| Cambio de autor desconocido | Git observa modificaciones locales, del índice, una rama o la base | Conservar la versión y verificar su procedencia |
| Relación inferida | Coincidencia de ruta HTTP, símbolo, tabla, importación o lógica | Revisar las fuentes y ejecutar la prueba del consumidor |
| Información obsoleta | Cambió la fuente, rama, worktree, referencia o vigencia | Volver a consultar y actualizar la declaración si sigue siendo válida |
| Cobertura parcial | Hay archivos omitidos, límites de tamaño, ramas sin analizar o lectura inestable | Acotar `impact` o `inspect` y completar con el compilador, el buscador o la prueba del proyecto |

`workmesh status` actualiza la vista desde Git y examina hasta cuatro ramas recientes por defecto. `--quick` deja fuera el análisis de ramas adicionales. `--branches 12` permite ampliar la muestra hasta veinte. `--deep` añade el grafo de importaciones del checkout actual. La salida estructurada se obtiene con `workmesh --json status`. Las opciones de identidad, cliente y JSON van antes del subcomando. En JSON, `sessions` describe las sesiones y `work` su actividad y otras fuentes. El mismo identificador puede aparecer en las dos vistas. Cuenta una vez cada sesión.

La CLI muestra junto a cada ruta si existe un plan, una edición prevista, una edición notificada por la herramienta o un cambio que requiere releerla. En MCP, `path_modes` conserva esa distinción para la misma muestra de `paths`. Un evento `edit` por sí solo no demuestra que hayan cambiado los bytes. Para `confidence=observed` se exige evidencia de contenido distinto del commit de cada sesión. En el mismo árbol, dos sesiones deben haber observado versiones diferentes y una de ellas debe seguir en disco. En árboles separados se comprueba cada versión en su propio directorio. La autoría personal y la incompatibilidad de ambos cambios siguen sin estar demostradas.

`same-file` señala trabajo en el mismo archivo físico. `same-path` compara rutas equivalentes en árboles distintos. `unattributed-change` pide releer un cambio sin identidad verificada. `source-changed` indica que el contenido ya difiere del observado. Si coincide con la última versión que registró una sesión ya cerrada o inactiva, el aviso la nombra. Si alguien lo cambió después por otra vía, el autor sigue siendo desconocido. `same-logic` compara cuerpos de funciones compactos y `same-symbol` nombres nuevos. Una coincidencia sugiere revisar una abstracción compartida. Reutiliza código solo si los requisitos y el ciclo de vida son compatibles.

`api-field-removed` y `api-route-removed` señalan posibles roturas. `signature`, `shared-type`, `export-removed` e `indirect-consumer` orientan la revisión de consumidores. `schema-review` distingue una revisión general de `schema-consumer`, que requiere una operación potencialmente incompatible. `dependency-divergence` identifica versiones distintas y `architecture` una dependencia que otro plan declaró evitar. Un aviso no equivale a un diagnóstico definitivo.

Al declarar una carpeta existente, Workmesh agrupa los avisos por carpeta y plan de la otra sesión durante un día. No recorre su contenido ni reserva los archivos. Si recibe una ruta directa por enlace simbólico antes de editar, en Codex y Claude puede indicar `path-unverified`. Comprueba el destino y los cambios pendientes por separado. La ruta enlazada queda fuera del análisis y del control de borrado.

## Cómo ampliar el análisis

1. Empieza con `workmesh impact lib/orders.ts`. La consulta da prioridad al archivo, los cambios en curso, las importaciones candidatas y las pruebas cercanas. Los recuentos incluyen lo observado antes de limitar las listas de ejemplos. Una búsqueda textual permite elegir qué leer primero. El grafo y las reglas de contrato determinan si hay relación.
2. Si cambias una interfaz compartida, usa `workmesh impact lib/orders.ts --deep`. Sigue las cadenas de importación que aparecen, abre los consumidores relevantes y ejecuta las pruebas correspondientes. La salida de `workmesh --json impact lib/orders.ts --deep` incluye `paths`, `findings`, `tests` y `coverage`. Si se redirige a una tubería, la salida de `impact`, `inspect` e `index` también es JSON.
3. Para comparar cambios simultáneos usa `workmesh --actor ID status --deep`. Se intenta resolver cada importación desde el árbol donde se está haciendo la edición. Una rama sin checkout carece de ese entorno. Una configuración ausente o ambigua reduce la confianza. En MCP pasa `deep: true` a `workmesh_status`, `workmesh_impact` o `workmesh_inspect`.
4. Si la lectura ampliada deja `pending`, usa `workmesh index` cuando lo necesites y repite la consulta original. `reused` cuenta firmas ya disponibles y `parsed` lecturas nuevas del analizador. El contador `surface_only` identifica archivos de tipos grandes con análisis limitado. Si aparece `search_partial`, la búsqueda de candidatos o referencias solo cubrió una parte de los lotes. Se conservan las coincidencias ya verificadas. Los valores `unavailable`, `limited`, `config_errors`, `ambiguous`, `unresolved_aliases` y `out_of_scope` requieren verificar la fuente o las herramientas del proyecto. Repetir el comando no soluciona por sí solo esos límites.
5. Con `stale` vuelve a leer antes de cambiar nada. `invalidated` cuenta las entradas retiradas. `discarded` indica que la consulta descartó el grafo local tras un cambio global. El índice no congela las ediciones de otros agentes.

### Reglas con una fuente vigente

Si el proyecto ya documenta un acuerdo, vuelve a su fuente. En prosa libre se vigila la huella del archivo. También puedes usar una asignación en una línea propia, como `order.submit=explicit`. Es opcional. Un agente que sabe que el acuerdo está aprobado puede registrar

```sh
workmesh --session servicio plan "Conservar la confirmación del pedido" --decide order.submit=explicit --source docs/current/orders.md
workmesh --session pantalla plan "Enviar al guardar el pedido" --propose order.submit=on-save
workmesh --session pantalla status --topic order.submit
```

Una única regla activa permite citar su sección. Cambiar la redacción, un ejemplo o el valor de esa sección obliga a comprobarla. Editar otra sección no invalida el acuerdo. La sección va del encabezado Markdown hasta el siguiente encabezado e incluye el contexto de los títulos superiores. Si se cambia de rama o desaparece la fuente, vuelve a comprobar la decisión. Los registros anteriores a 1.3 que citaban el archivo entero conservan ese alcance.

- En `order.submit=explicit @until 2027-03-01` la validez termina al comenzar el 1 de marzo en UTC. Una fecha inválida no equivale a permiso indefinido.
- Los encabezados simples como `Propuesta`, `Borrador`, `Draft` o `Proposed` distinguen propuestas. `Historial`, `Obsoleto`, `Ejemplo` o `Retired` retiran reglas del análisis, también bajo subtítulos. Los bloques de código se ignoran como declaraciones. Consulta los [patrones concretos](../workmesh/rules.py). Una frase arbitraria, una tabla o una convención propia del proyecto pueden requerir lectura humana.
- Cuando una clave aparece con asignaciones reconocibles, `--decide` exige un único valor vigente que coincida. Si hay dudas usa `--propose`. La presencia de una línea en la documentación nunca prueba que esté aprobada ni autoriza una operación.
- En `status --topic order.submit` se buscan lugares donde comprobar la regla. Con `--actor ID status --deep` también se cotejan las claves vigentes de la tarea de al menos tres caracteres. Se priorizan las fuentes habituales del proyecto y se abren hasta 40 candidatas dentro del presupuesto. El informe muestra rutas y líneas, sin transcribir la regla encontrada. Las consultas breves normales y los eventos de edición omiten esta búsqueda. Comprueba también las instrucciones y convenciones que queden fuera de la muestra.
- Si el documento está en otro clon, consulta el procedimiento de [cotejo entre equipos](relay.md).

### Leer una señal concreta

| Señal | Ejemplo | Respuesta adecuada |
|---|---|---|
| `alias-review` | Se cambió una interfaz y otro agente importa su nombre mediante un alias | Resolver el alias desde el árbol del consumidor y verificar el símbolo |
| `api-review` | Un cliente usa un envoltorio o una regla de proxy que podría apuntar al endpoint editado | Confirmar la URL final, el método y el entorno de ejecución |
| `api-request-review` | El servidor pasó de leer `req.body.qty` a `req.body.quantity` y un cliente sigue enviando `qty` | Comprobar si el servidor aún acepta el nombre antiguo y ensayar la petición |
| `api-field-removed` | El servidor quitó `price` de un objeto conocido mientras la pantalla lo sigue leyendo | Mantener compatibilidad o adaptar la pantalla y probar la respuesta |
| `export-removed` | Un módulo dejó de publicar un símbolo que también se exportaba a través de otro archivo | Revisar importadores concretos, incluso si el archivo intermedio sigue intacto |

Los tres avisos de revisión permiten continuar en paralelo. Solo una dependencia confirmada justifica posponer la operación afectada. Antes de retirar código comprueba también los consumidores fuera del repositorio. La ausencia de hallazgos tiene el alcance de lo que se pudo observar.

## Coordinar un relevo

Cada sesión mantiene título, estado, revisión y rutas declaradas u observadas. Usa `--expected N` en una actualización condicional cuando hayas tomado una decisión sobre una lectura anterior. Si la revisión cambió, vuelve a consultar. Si el informe indica `renew_plan`, la sesión está inactiva o cerrada. Si vas a retomar la tarea, vuelve a declarar el plan vigente y consulta el estado antes de integrar. La consulta por sí sola conserva el estado inactivo. En MCP, volver a declarar un título con el mismo identificador tras `SessionEnd` reactiva la sesión. Un plan marcado como bloqueado mantiene su estado hasta que lo cambies. Con `--replace` se inicia otro plan en esa misma sesión y se retiran rutas y declaraciones temporales anteriores. Las decisiones confirmadas tienen vigencia propia.

```sh
workmesh --actor ID update --status blocked --needs ID_DEL_PROVEEDOR
workmesh --actor ID update --status active --expected 8
workmesh --actor ID finish --status integrated
```

El estado puede ser `pending`, `active`, `blocked`, `ended`, `done`, `abandoned`, `superseded` o `integrated`. Se derivan además `idle`, `switched` y `unavailable`. Al retomar una tarea cerrada revisa el estado, las decisiones y Git con una identidad propia. Una sesión caducada no autoriza a eliminar su trabajo. Si cambias de rama se obtiene otra identidad. Al recuperar un checkout anterior, revisa la fecha y el contenido antes de reanudar.

En un checkout con HEAD separado, los commits consecutivos y el rebase de la misma tarea conservan el plan y el buzón mientras Git permite identificar el punto de partida. Pasar a otra revisión con `git switch --detach` establece un contexto diferente. Si Git tarda demasiado o falta el registro local, el informe indica cobertura parcial y aísla cada revisión hasta que pueda comprobarla. Antes de sustituir el plan, consulta el estado de nuevo. La revisión de Git se comprueba por separado. Al cambiar de rama, consulta el identificador actual de la sesión antes de enviar un mensaje. Si la rama original ya no está activa en ese worktree, `send` lo indica. Si reutilizas la terminal para otra tarea sin cambiar de rama, inicia el plan con `--replace`.

## Pruebas en proporción al riesgo

`workmesh impact` toma los cambios locales o una lista de archivos concretos. Si pasas una carpeta, pide elegir los archivos para evitar un informe vacío que oculte consumidores. En documentos, copy y estilos omite la indexación de código. Para componentes y lógica busca pruebas importadoras, nombres afines y consumidores indirectos. En `findings` contrasta cambios de contrato con código existente, incluso si el consumidor sigue intacto. Una coincidencia `same-logic` incluye ambos archivos para que el agente pueda revisar una posible reutilización. Contratos, esquemas, autenticación, permisos y cambios transversales añaden las comprobaciones de su categoría. Respeta los requisitos del proyecto, incluida cualquier prohibición de ejecutar suites en paralelo.

`priority_tests` sugiere hasta seis puntos de partida. Reserva espacio para el consumidor con un hallazgo, las pruebas seleccionadas y la prueba propia del módulo cuando se pueden identificar. Después reparte el resto entre consumidores. Si una prueba importa una utilidad y también el componente afectado, el camino mostrado puede pasar por el componente aunque sea más largo. `tests` muestra hasta 60 candidatas. `test_count` cuenta las encontradas, `direct_test_count` las que dependen directamente de la ruta consultada y `test_support_count` los archivos de apoyo o de ejecución incierta. `test_support` muestra hasta 20 de ellos para poder revisarlos. `direct_count` excluye los archivos de prueba. Una prueba seleccionada junto con el archivo que importa sigue contando como directa. Los nombres por sí solos se comparan dentro de la misma carpeta lógica y familia de lenguaje. Verifica que el ejecutor del proyecto reconozca cada candidata. La lista inicial orienta el trabajo y deja vigentes todas las comprobaciones obligatorias.

```sh
workmesh impact docs/guide.md
workmesh impact src/auth/session.ts
workmesh inspect lib/orders.ts --symbol Order --deep
workmesh inspect package.json --deep
```

`inspect` comprueba un archivo concreto en Git aunque quede fuera de la muestra general. Rechaza las carpetas. Al inspeccionar un archivo tiene en cuenta los planes activos sobre su carpeta y las carpetas superiores. Si hay trabajo sin commit, `uncommitted` indica el estado del índice y del archivo. `previous_sessions` señala sesiones anteriores que lo tocaron, sin atribuirles el contenido actual. También informa de consumidores, documentación, actividad concurrente y posibles dependencias sin importación observada. Los usos externos quedan en `unknown`. Comprueba también carga dinámica, publicación de paquetes, clientes externos, configuración del compilador y pruebas de integración. No hay borrado automático.

### Compartir solo una comprobación opcional

```sh
workmesh --session api verify --tag parser --share --context py-runtime-A -- python3 -IBS tests/parser_check.py
```

Usa una orden que ya conozcas y un identificador que distinga las dependencias externas, el entorno de ejecución y los servicios de la prueba. Este ejemplo requiere que el archivo exista. `verify` invoca exactamente el programa indicado en la raíz del proyecto, sin intérprete de comandos adicional. Con `--json` se separa la salida del programa a stderr.

El resultado normal es `passed` o `failed`. Un éxito con huella completa puede pasar a `reused` durante 15 minutos dentro del mismo worktree. Dos directorios distintos ejecutan su propia comprobación incluso si apuntan al mismo commit. El estado `running` indica que otro proceso ya comprueba entradas equivalentes. `obsolete` indica que las entradas cambiaron durante la ejecución. Ambos devuelven 75, que significa que la comprobación aún no da un éxito útil. Sin `--share` se ejecuta siempre. El plugin vuelve a comparar las entradas después de ejecutar y antes de aceptar un éxito en caché. Los controles conocidos `pr-ready`, `verify:changed`, `verify:local`, `merge-queue`, `pre-commit` y `pre-push` se excluyen de la reutilización. Nunca compartas ninguna otra comprobación obligatoria.

El entorno completo cuenta, incluidas las diferencias entre terminales. Se descarta la reutilización ante cualquier entrada ignorada, sensible, excluida o inaccesible, enlace, submódulo, índice no resuelto, checkout disperso detectado o exceso de presupuesto. Esto incluye muchos proyectos con `node_modules`. Un cambio externo no declarado es indetectable. Cuando hay duda, omite `--share`. El plugin no cancela programas ajenos, no asume que una verificación iniciada pasó y no toma decisiones de publicación.

## PR e integración

Pide al cliente autorizado una captura actual de PR abiertas. En T3 se usa `pull_request_list`. Elimina títulos, autores, cuerpos y URL. Envía solo números, ramas, estado de borrador y, si está disponible, el SHA completo del encabezado. También se admiten los nombres `headRefName`, `baseRefName` y `headRefOid`.

```sh
printf '%s' '[{"number":17,"headBranch":"api/orders","baseBranch":"main","isDraft":true}]' | workmesh prs
workmesh --json status --branches 8
```

La captura sustituye la anterior y caduca al cabo de una hora. `matching-head` vincula la revisión observada, `branch-name` solo coincide por nombre y `declared` procede del agente. Si el SHA contradice la rama, no se asigna esa PR por inferencia. `order.pull_requests` agrupa trabajos documentados como dependientes e indica ciclos. Los grupos paralelos solo describen dependencias conocidas. Primero resuelve incompatibilidades y confirma la base real. El plugin no ejecuta `fetch`, comprueba el estado local disponible y no invoca operaciones de escritura de Git.

## Configuración e incidentes

La configuración se guarda en la base privada de cada repositorio y se comparte entre sus worktrees. No se ejecuta configuración descargada junto con el código. La configuración global se limita a la instalación, los clientes elegidos y la ruta opcional `WORKMESH_HOME`, que debe ser absoluta, privada, local y coherente entre procesos.

```sh
workmesh config
printf '%s' '{"base":"origin/trunk","ttl":1200,"exclude":["fixtures/private/*","**/generated/*"]}' | workmesh config
printf '%s' '{"enabled":false}' | workmesh config
printf '%s' '{"enabled":true,"base":null}' | workmesh config
```

La rama configurada debe existir localmente. Si se renombra o desaparece, `doctor` muestra `base_available=false`. Puedes asignar el nuevo nombre o volver a la detección automática con `{"base":null}`. La ruta del estado privado de ese proyecto aparece en `state_directory`. El [ejemplo de configuración](../examples/config.json) contiene valores iniciales y dos exclusiones opcionales. `ttl` admite entre 60 y 86400 segundos y vale 1800 por defecto. `exclude` usa patrones de `fnmatch` sobre rutas relativas. `enabled=false` silencia hooks y herramientas MCP. La CLI sigue disponible para inspección manual y recuperación. `guard` viene desactivado. Activarlo solo puede detener un borrado explícito detectado por el adaptador Codex cuando otra sesión activa acaba de notificar esa misma versión en el mismo árbol, existe evidencia de un cambio de contenido y Git todavía encuentra trabajo sin commit en la ruta. La comparación de contenido alcanza 1 MiB por archivo. Si Git no responde a tiempo, el control conserva el aviso de coincidencia y permite continuar. Separa el borrado de las partes independientes del parche. Los comandos de shell y otros editores quedan fuera de esa protección.

Si falla el cliente, continúa con las comprobaciones del proyecto y ejecuta `workmesh doctor`. Revisa permisos, versión del intérprete, Git y el checkout. Para aislar una base dañada conserva el directorio completo, incluidos WAL y SHM, tras cerrar todos los clientes. Prueba en una ruta privada nueva con `WORKMESH_HOME`, sin mezclarla con el estado anterior. No compartas ese directorio por sincronización en nube o NFS. [Detalles de la arquitectura](architecture.md).
