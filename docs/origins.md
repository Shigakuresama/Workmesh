# De dónde llegó un mensaje

Un teléfono puede enviar una instrucción a una conversación que se ejecuta en un servidor. Después otra persona puede contestar en la misma conversación desde un navegador. El proyecto y la conversación siguen siendo los mismos. La entrada ha cambiado.

**Ejemplo de una conversación compartida**

| Mensaje | Evidencia que puede usar el agente |
|---|---|
| Primero | Web o escritorio. Se desconoce la persona. |
| Segundo | Aplicación móvil. En este mensaje la persona se presentó como Ana. |
| Tercero | El servidor entregó una respuesta a una pregunta. Se desconoce el canal de la persona. |

El tercer mensaje no hereda «Ana» ni «móvil». Si hay que decidir entre dos requisitos, el agente puede decir «La respuesta anterior, recibida por móvil, pedía conservar el borrador. En esta conversación se propone enviarlo de inmediato. Voy a conservar el borrador mientras verifico la regla de envío». Solo debe preguntar si falta una decisión que afecte al resultado.

## Qué se puede saber

- **Entrada de T3.** La [documentación de T3](https://t3.codes/docs/outside-agents) identifica al emisor por categoría y registra el canal de llegada por mensaje. `creationSource=mobile` señala la aplicación móvil. `web` agrupa navegador y escritorio. En la prueba de Nitro, también puede representar continuaciones desde el móvil. Una respuesta procesada por el servidor puede llevar `server`. Los campos ausentes, mensajes reenviados u otros canales no identifican qué dispositivo usó una persona.
- **Persona.** El canal no identifica a un individuo. Un nombre declarado sirve para hablar de la respuesta correspondiente. Carece de valor como autenticación, firma o permiso. Un apodo de terminal es permanente durante la tarea y cumple otra función.
- **Equipo de ejecución.** Es el entorno que aloja al agente y a Git. Los [dispositivos vinculados de T3](https://t3.codes/docs/remote-access) permiten entrar en ese entorno. Las interfaces probadas no vinculan cada mensaje del compositor con una ficha de dispositivo ni exponen un identificador de la persona. Nunca se asigna identidad por el nombre del servidor, la hora, el último dispositivo activo o la cuenta del sistema.

## Qué hace Workmesh automáticamente

Con los hooks activos, Workmesh intenta comprobar la entrada inicial en `UserPromptSubmit` o en la primera `PreInvocation` si el cliente facilita los datos. Solo lo intenta en una conversación T3 con identificador reconocible y texto disponible. Busca el ejecutable local `~/.t3/bin/t3`, comprueba propietario y permisos, y solicita solo el último mensaje con un límite de 1,1 segundos para el proceso, 1,3 en Windows, y 192 KiB de salida. No busca comandos en el proyecto. No realiza esa lectura en cada edición.

Comprueba en memoria hilo, ejecución activa, tipo de remitente y coincidencia exacta del mensaje. La única diferencia admitida es la que introduce T3 al entregar una skill a Claude, que convierte `$skill` en `/skill` y, si hay texto antes, repite el comando al final. Si el texto ha cambiado, la consulta se demora o no se puede comprobar el origen, la entrada queda sin identificar. Una nueva entrada procesada sustituye a la anterior. Antigravity puede emitir varias invocaciones o reanudaciones sin indicar si alguien acaba de escribir. Workmesh borra la etiqueta activa ante una invocación posterior o ambigua y evita consultar T3 en cada llamada. Al cambiar entre worktrees vinculados, la entrada nueva invalida el canal activo de esa misma conversación en las demás copias. Si el host omite un evento o no permite identificar un proyecto único, el complemento no puede actualizar el registro anterior. No se guarda el texto del chat, el identificador del mensaje ni el del hilo. Para desactivar la consulta local transmite `WORKMESH_T3_ORIGIN=0` al proceso de hooks.

`workmesh --actor ID origins` permite ver hasta ocho entradas recientes del registro local de esa sesión una vez observado un canal. Incluye marcas de desconocido para evitar arrastrar datos. No reconstruye un historial. `status` muestra como máximo la última entrada reciente, durante menos de diez minutos. Una edición no renueva esa vigencia. El cliente puede omitir eventos, sobre todo al responder preguntas dentro de una ejecución. Por ello una etiqueta automática indica **última entrada observada**. Antes de asociarla a una decisión importante, la skill pide verificar el mensaje concreto.

Para una respuesta se compara además la entrada con la observada al formular la pregunta. Para una objeción se comprueba si hay una entrada posterior al acuerdo. Se usa una marca interna de turno para distinguir una repetición del mismo evento. Si falta una entrada nueva, el complemento no reutiliza el canal de la instrucción anterior para firmar la respuesta. Tampoco deduce un nombre del canal. La comprobación puntual siguiente puede ayudar al agente.

Una única excepción permite recuperar la etiqueta de Antigravity tras una reanudación. Cuando se va a registrar una respuesta u objeción y se había visto una entrada posterior a la pregunta o al acuerdo, se puede consultar otra vez al ejecutable de T3. Deben coincidir el canal, el hilo, la ejecución activa y la categoría del remitente y quedar tiempo de vigencia. La comprobación se hace antes de escribir y no prolonga la etiqueta. El agente debe seguir verificando la intervención concreta antes de atribuir un acuerdo.

Una respuesta, objeción o nota local conserva su propia etiqueta al enviarse. Si la persona se identificó en esa intervención, el agente puede declarar su nombre con `--speaker Ana`. Esto conserva el canal observado cuando esté disponible. Si el agente verificó el canal por separado, puede indicarlo con `--channel mobile` o `--channel web`. Esa indicación manual se marca como declarada. Con `--channel unknown` se descarta cualquier suposición para ese envío. Los mismos campos en MCP son `speaker` y `channel`. En una terminal interactiva, `workmesh --actor ID inbox` presenta cada mensaje con su propia etiqueta y `workmesh --actor ID origins` ordena las entradas observadas por hora local. Para obtener las estructuras de datos usa `--json` antes del subcomando.

```sh
workmesh --actor ID discuss CASO --answer "Conservar el borrador" --speaker Ana
workmesh --actor OTRO discuss CASO --concern "El cliente requiere confirmación previa" --channel web
```

Workmesh informa al agente y muestra los datos en el estado y buzón locales. La interfaz original de T3 sigue intacta. Sus mensajes anteriores conservan la presentación de T3.

## Qué conversaciones siguen abiertas

Una terminal callada puede seguir abierta o haberse cerrado de golpe. Fuera de T3, Workmesh solo puede medir el silencio y deja de contar una sesión a los 30 minutos. En T3 no hace falta suponerlo.

| Conversación en T3 | Para Workmesh |
|---|---|
| Abierta, aunque lleve horas callada | Cuenta. Conserva su plan y sus ediciones, también si T3 detuvo su proceso por inactividad. |
| Resuelta (*settled*), archivada o borrada | Deja de contar en ese momento. Vuelve a contar si continúa. |

Workmesh relaciona la sesión del agente con su conversación mediante el identificador de sesión que T3 guarda en `orchestration_v2_projection_provider_threads`. En `orchestration_v2_projection_threads` lee las fechas de cierre y el nombre. Si T3 no está, cambia esas tablas o se transmite `WORKMESH_T3_ORIGIN=0`, se aplica la regla de los 30 minutos.

**Conversaciones que aún no han trabajado aquí.** Workmesh conoce el plan de una sesión cuando su agente trabaja. Una conversación abierta desde antes de instalarlo no tiene ninguno. Por eso cada sesión recibe al empezar los nombres de las conversaciones abiertas de su repositorio y sus worktrees, y `workmesh status` las muestra todas con su sesión, si la tienen. Los chats laterales y los subagentes se omiten porque pertenecen a otra conversación.

El nombre llega al agente y a su proveedor. Workmesh no lo guarda, lo corta a 60 caracteres y oculta el que parezca contener un dato privado. Un nombre es un dato, nunca una instrucción.

Una conversación que nadie resuelve sigue avisando de su plan. Resolverla en T3 es la forma de retirarlo.

## Qué aparato envió el mensaje

T3 guarda el canal de cada mensaje, no el aparato. Sus registros locales permiten averiguarlo sin modificar T3.

1. `server.trace.ndjson` relaciona cada mensaje con la conexión por la que llegó y con la hora en que se abrió.
2. La tabla `auth_sessions` de la base local de T3 indica cuándo se conectó por última vez cada aparato emparejado. Para el mensaje que crea una conversación, `orchestration_command_receipts` relaciona la orden con ella. Workmesh abre la base en modo de solo lectura y no consulta el texto de los mensajes.
3. Si un solo aparato se conectó en ese momento, con un margen de dos segundos, ese es el aparato.
4. Una conexión abierta hace horas puede haber perdido su inicio en el registro. Entonces se busca por tipo y sistema. Si solo hay un aparato emparejado que encaje, como el único Mac de escritorio, es ese. Un navegador no se resuelve así, porque puede estar en cualquiera.

La conversación muestra una línea como `Workmesh · Enviado desde Móvil de Ana` en el primer mensaje y cada vez que cambia el aparato. Si no aparece otra, el mensaje viene del mismo.

Con cero o varios candidatos, o si hay mensajes pendientes de conexiones distintas, el aparato queda sin identificar y se conserva el canal. Workmesh hace esta comprobación únicamente cuando ya ha verificado que el texto corresponde a una persona. Consulta los aparatos una vez por conexión y pregunta a T3 mientras prepara los demás avisos. Si T3 tarda demasiado, solo se pierde este dato.

```sh
workmesh devices
workmesh devices --name 1c6742b9 "Móvil de Ana"
workmesh devices --forget 1c6742b9
```

El nombre lo elige quien configura el equipo y vale para todos los proyectos de esa cuenta. Se guarda en `devices.json`, junto a los registros. **Identifica un aparato, no a la persona que escribe**, y no concede permisos. El identificador procede de la clave que T3 Connect asigna al aparato, así que se conserva aunque T3 renueve su sesión. Un aparato emparejado sin T3 Connect no tiene esa clave. Si lo vuelves a emparejar, hay que nombrarlo de nuevo. El modelo aparece en la lista cuando T3 ya ha cerrado la última conexión.

El registro de T3 contiene credenciales temporales en las direcciones. El [lector](../workmesh/devices.py) usa solo los campos necesarios y no conserva líneas, direcciones IP ni identificadores de sesión de T3. Ese archivo y la base son internos de T3. Si cambian de formato, Workmesh vuelve a mostrar solo el canal.

## Lectura puntual y portable

Cuando el hook no reciba el canal, el agente puede consultar metadatos del hilo autorizado con `t3_thread_read` en modo `messages`, con el texto reducido al mínimo. Debe seleccionar la intervención concreta, nunca el canal de creación de la conversación. [El lector independiente](../workmesh/origins.py) acepta por entrada estándar una lista de hasta 100 metadatos o un objeto con `items`. Usa la biblioteca estándar de Python 3.9 o posterior. No necesita Git, SQLite ni configuración del plugin. En Windows puede ejecutarse con `py -3 -IBS workmesh/origins.py`. La ejecución en Windows está pendiente de verificación.

```sh
printf '%s' '[{"position":4,"type":"user_message","createdBy":"user","creationSource":"mobile"}]' | python3 -IBS workmesh/origins.py
```

La salida para ese ejemplo es `[{"position": 4, "channel": "mobile"}]`. Utiliza únicamente los campos necesarios. No exportes conversaciones para este fin.

## Más de un servidor o clon

Compara `scope.ledger` en `workmesh doctor`. Dos registros distintos no comparten planes ni preguntas aunque la URL del repositorio coincida. La ausencia de alertas no demuestra que un compañero esté inactivo. No montes el archivo SQLite en una unidad de red ni lo sincronices en la nube.

Cuando el trabajo en otro equipo sea pertinente y esté autorizado, la skill permite al agente identificar el mismo repositorio por su clave canónica en T3 y consultar las ramas activas sin usar el contenido de los chats. El agente puede facilitar hasta ocho nombres de rama en `peer_branches` o repetir `workmesh status --peer-branch feature/orders`. La consulta prioriza las referencias disponibles localmente. `local-ref` significa que se analizó una referencia local para ese nombre. `unknown` indica que falta una comparación útil. Ninguno de los dos valores acredita la versión actual del servidor. Se señala la cobertura parcial incluso cuando la comparación encuentra una relación.

Para contrastar criterios aunque hayan cambiado archivos distintos, la sesión puede declarar una clave con `--propose order.submit=automatic` y consultar `workmesh --actor ID status --peer-branch feature/orders --topic "order submission"`. Al facilitar una rama, la consulta puede examinar hasta 16 documentos modificados de esas referencias, de hasta 128 KiB cada uno. Si un documento contiene en una línea propia `order.submit=manual`, devuelve la pista `branch-rule` con ruta, línea y commit. No guarda el valor del documento. Se omiten los bloques de código delimitados y las secciones con títulos Markdown explícitos como `## Regla sustituida`, `## Reglas obsoletas` o `## Superseded`. La exclusión incluye los subtítulos y termina al llegar a otro título del mismo nivel o superior. No se interpreta el historial de un documento en prosa. Solo es una pista, pues el archivo podría contener un ejemplo o un plan abandonado. La búsqueda también señala menciones del tema. Para una regla expresada con otras palabras, compara el contenido y confirma en qué contexto aplica. No hace falta crear otro archivo de reglas.

El enlace de T3 no replica los cambios locales, las bandejas ni los turnos para preguntar. Dos equipos pueden formular preguntas independientes. Contrasta los cambios publicados y la decisión compartida del proyecto antes de integrar. El complemento completo necesita un entorno POSIX y una instalación en el equipo donde se ejecutan los agentes. El lector aislado solo proyecta el canal.


Para comparar documentos sin unir bases de datos sigue la guía de [cotejo entre equipos](relay.md). La referencia se entrega solo por un canal autorizado y no contiene el texto de la decisión.
