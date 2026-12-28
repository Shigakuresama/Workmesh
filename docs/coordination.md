# Cómo coordinar varias terminales y personas

Abre una conversación por tarea en el mismo repositorio, incluso en dos terminales de Codex. Los clientes con hooks activos registran sus eventos. El agente puede declarar en una frase su objetivo y los archivos o contratos que prevé tocar. Si nadie declaró una intención, Workmesh la deja como desconocida.

Si el equipo donde corre el agente es diferente del que envía las instrucciones, revisa [la procedencia de los mensajes y la cobertura entre equipos](origins.md). El canal de T3 pertenece al mensaje individual. La sesión pertenece al trabajo en curso.

## Qué deberían ver

| Situación | Respuesta del agente |
|---|---|
| Archivos independientes o una relación débil | Continúa y comprueba en silencio lo que pueda afectarle. |
| Dos tareas apuntan al mismo archivo | Muestra la [caja de pregunta](#cajas-de-pregunta) y sigue la respuesta. |
| El archivo ya tenía cambios locales | Avisa de que encontró cambios previos, conserva su contenido y evita asignarles un autor. |
| Una pantalla usa una versión antigua de una API | Comprueba el consumidor y el contrato. Si puede conservar la compatibilidad dentro de la tarea, explica cómo y sigue. |
| Dos decisiones incompatibles o una eliminación que pisaría trabajo | Aplaza esa operación, propone una salida y plantea una sola pregunta si hace falta elegir. Las demás tareas pueden continuar. |
| Se cambia la evidencia tras una respuesta | Comprueba si sigue resolviendo el problema. Un guardado o una persona nueva por sí solos no justifican volver a preguntar. |
| Hay una objeción a la respuesta | Explica las dos necesidades, preserva los cambios y difiere solo el efecto incompatible. |
| Hay una respuesta compartida | Contrasta el acuerdo con la evidencia actual. No concede permiso para borrar, publicar ni omitir controles. |

**Ejemplo de aviso en el chat**

> La otra sesión de Codex trabaja en el mismo formulario. Sus cambios afectan al cálculo del total y los míos al texto del botón. Voy a conservar el cálculo, editar solo el botón y comprobar el formulario.

**Ejemplo de consulta cuando la elección afecta al producto**

> El móvil todavía usa el campo `price` y el servidor va a sustituirlo por `total`. Recomiendo conservar ambos hasta actualizar el móvil. ¿Mantenemos esa transición o coordinamos el cambio de los dos clientes en una sola entrega?

La pregunta se responde normalmente en el chat que la planteó. El agente registra un resumen breve y comparte el resultado en el buzón de las sesiones afectadas. Las demás reciben la novedad con su próximo evento compatible o al consultar el estado. Una ventana inactiva no se activa sola.

## Cajas de pregunta

Queremos que quien usa los chats decida cuando dos conversaciones se cruzan. Antes el agente solo recibía un aviso y lo resolvía por su cuenta. Ahora Workmesh reserva la pregunta para un solo chat y le entrega la caja ya escrita, que empieza por «Workmesh:» y nombra la otra conversación con el título que se ve en T3.

> **Workmesh:** «RentCast en el mapa» también está cambiando application-repository.ts. ¿Cómo seguimos con esa parte?
>
> Seguir en paralelo (Recomendado) · Que lo haga este chat · Que lo haga el otro

| Qué coincide entre dos conversaciones abiertas | Qué pasa |
|---|---|
| El mismo archivo de código, planeado o editado en el último día | Caja |
| Propuestas, decisiones o versiones de contrato distintas para la misma clave | Caja con los dos valores |
| Una borra un archivo que la otra está cambiando | Caja |
| Solo listas que toca casi todo cambio: traducciones, changelog, lockfiles, documentos, tipos generados | Aviso, sin caja |
| Carpetas cercanas, títulos parecidos, ramas o cambios sin autor conocido | Aviso, sin caja |
| Una conversación y los ayudantes que ella misma lanzó | Nada. Se coordinan entre ellas |

**Cómo llega.** La caja sale con el resultado de `workmesh_plan`, con el siguiente mensaje de la persona o al ir a editar. Si el agente intenta editar esa parte sin haber preguntado, Workmesh retiene esa edición una sola vez. Repetirla funciona, así que un fallo nunca deja el trabajo bloqueado. Si la persona pidió que no le pregunten, el agente toma la opción recomendada, la registra y lo cuenta en su respuesta.

**Una sola vez.** Un chat muestra una caja a la vez. Cada par de chats recibe una pregunta por asunto al día, aunque aparezcan más archivos, y una respuesta solo cierra lo que la caja mostró. Si alguien no está de acuerdo en el otro chat, la objeción vuelve al que preguntó. Si tres chats tocan el mismo archivo, la caja nombra a los otros dos. Si un chat llega con uno de los valores que la caja ya mostró, espera esa misma respuesta. Con un valor nuevo sí se vuelve a preguntar. Acordar que los dos editen no autoriza a borrar el archivo. El otro chat avisa de que ya se está preguntando y, cuando hay respuesta, la lee y la sigue aunque el cruce haya desaparecido.

**Cambios desde la terminal.** Claude cambia la mayoría de los archivos con comandos y no con su herramienta de edición. Después de un comando que puede escribir, Workmesh mira qué archivos sin commit se escribieron mientras corría, en la carpeta actual y en los worktrees que nombra, y los registra como trabajo de esa conversación. Si coinciden con otra, la caja sale en ese momento. El comando nunca se guarda. Los de solo lectura salen antes de consultar Git.

**Trabajo ya integrado.** Si la rama base ya contiene la versión de un archivo que dejó un chat, ese chat deja de contar para ese archivo aunque siga abierto en T3.

**Apagarlas.** `printf '%s' '{"questions":false}' | workmesh config` vuelve a los avisos sin caja en ese proyecto.

**Límites.** El agente muestra la caja con su propia herramienta: `AskUserQuestion`, `request_user_input_async` o `ask_question`. T3 acepta solas las peticiones de un servidor MCP cuando Codex tiene acceso completo, por eso Workmesh no abre la caja directamente. En Codex y Antigravity solo se observan las herramientas de edición y los planes. Un archivo borrado desde la terminal tampoco se detecta.

## Cuándo investigar antes de avisar

Una pista marcada `review` la recibe el agente para comprobarla. Por sí sola no crea una pregunta, una orden de integración ni una notificación para la persona. Si se descubre una incompatibilidad concreta al revisar, explica qué ocurriría y qué operación puede esperar. No pidas elegir solo porque dos descripciones sean diferentes.

| Ejemplo | Qué comprobar |
|---|---|
| Dos pantallas piden valores distintos de una misma clave | `consumer-review`. Leer qué admite realmente el proveedor. |
| Dos claves parecidas o una diferencia como `draft` y `draft-only` | `key-review` o `wording-review`. Comparar alcance, condición y efecto antes de unificar. |
| Una tarea propone reintentar y otra comprobar primero | `intent-clue`. Revisar el resultado si el primer intento ya se procesó. |
| Cambió la sección de una decisión | `source-review`. Consultar la nueva evidencia. Una propuesta distinta de una regla documentada también puede generar un aviso `source-rule` con la ubicación. |
| Dos cambios coinciden en una prueba o una llamada compuesta | `joint-check`. Usar el ejemplo señalado por `status --deep` para probar el comportamiento conjunto. |

**Compatibilidad declarada.** Un proveedor puede indicar `--provide invoice=v1+v2` durante una transición. Si tres consumidores esperan por separado `v1`, `v2` y `v3`, solo el proveedor y el tercero necesitan resolver la versión desconocida. Las demás sesiones no reciben esa conversación por compartir la clave. Esta convención solo se aplica a versiones enteras simples `vN`. Para versiones semánticas, nombres de campos y calificadores de negocio se mantiene la comparación explícita. Comprueba los datos reales aunque las etiquetas coincidan.

**Cuando el título no basta.** «Solo guardar en este equipo» y «sincronizar cada guardado» pueden pasar inadvertidos. Declara `--propose notes.sync=local` o `--propose notes.sync=on-save` en la tarea correspondiente. Si la decisión sigue abierta, compara un ejemplo sin conexión y otro al recuperarla. Una mera coincidencia de nombres nunca decide qué persona tiene razón.

## Cómo identificar cada terminal

Cada aviso puede mostrar el cliente y seis caracteres de su identificador. Dos personas pueden usar el mismo cliente y una persona puede tener varias sesiones. El sistema no deduce identidades mirando el usuario del sistema, los prompts o el historial.

Si deseas apodos, di al agente «Usa el apodo Este para esta sesión de Workmesh». El agente puede registrarlo con `workmesh_plan` o `workmesh --actor ID update --alias Este`. Los apodos son datos declarados. Los ves en `workmesh status` y en la salida de las herramientas. Las instrucciones automáticas llevan identificadores y texto fijo. No pegues datos privados en nombres ni mensajes.

Si inicias directamente el cliente desde el shell, puedes asignar un apodo a esa invocación.

```sh
WORKMESH_ALIAS=Este codex
```

**Excepción al reanudar la misma conversación**. Si el cliente envía exactamente el mismo identificador, con la misma rama, directorio y agente, las dos terminales resultan indistinguibles. Lo más fácil es abrir otra conversación. Si necesitas conservar el mismo identificador, asigna un valor de `WORKMESH_TERMINAL` a cada proceso al arrancarlo, siempre que el cliente lo transmita a sus hooks. Por ejemplo, `WORKMESH_TERMINAL=izquierda` en una terminal y `WORKMESH_TERMINAL=derecha` en la otra. Conserva el mismo valor mientras dure cada proceso. Los apodos por sí solos no separan una identidad duplicada.

## Qué llega automáticamente

- [Codex](https://developers.openai.com/codex/hooks/) admite el aviso `systemMessage` en su interfaz o flujo de eventos y contexto adicional para el agente. Comprueba la confianza de los hooks con `/hooks` si has cambiado de perfil.
- [Claude Code](https://code.claude.com/docs/en/hooks) admite el aviso y el contexto por separado. Un cliente que consume su flujo de eventos decide cómo representarlos.
- [Antigravity](https://antigravity.google/docs/hooks/) recibe contexto y el aviso mediante `injectSteps` y `metadata.user_markdown` en los puntos admitidos como `PreInvocation`. Los eventos de herramienta no inyectan mensajes. Los cambios externos observados se conservan hasta tres minutos para la siguiente invocación. La skill también pide al agente que explique el solapamiento.

La skill pide al agente que comunique el solapamiento con el archivo o contrato verificado. Ver una respuesta del hook no demuestra que el anfitrión haya pintado un aviso o que alguien lo haya leído. Si dudas, `workmesh status` muestra las sesiones y los casos vigentes. Las ediciones hechas con comandos arbitrarios, fuera de las herramientas de edición del cliente, pueden aparecer solo en Git o en una comprobación posterior.

## Reproducir una elección

La demo `python3 -IBS tools/demo.py` usa un repositorio temporal y respuestas de ejemplo. Para practicar manualmente en otro repositorio de prueba, abre dos terminales. Las siguientes llamadas declaran contexto y no cambian el código.

**Terminal de la API**

```sh
workmesh --session api plan "Cambiar importes" --alias Api --provide orders=v2
```

**Terminal del móvil**

```sh
workmesh --session movil plan "Mostrar importes" --alias Movil --use orders=v1
workmesh --session movil status
```

El informe muestra `contract-mismatch` y el caso. Sustituye `CASO` por sus 16 caracteres hexadecimales sin `#`. Ante una elección realmente necesaria, cualquiera de las dos sesiones puede solicitar el turno.

```sh
workmesh --session movil discuss CASO
workmesh --session api discuss CASO
```

Solo la primera llamada válida devuelve `ask`. La siguiente devuelve `pending`. Tras la respuesta explícita de la persona en la primera sesión, esa sesión comparte únicamente el resumen pertinente.

```sh
workmesh --session movil discuss CASO --answer "Conservar v1 hasta migrar el móvil"
workmesh --session api inbox
workmesh --session api status
```

En MCP se usa `workmesh_discuss` con los campos `actor` y `case`. Se añade `answer` al registrar la respuesta. El turno dura como máximo diez minutos. Si caduca, nadie obtiene permiso implícito. Si cambian los participantes o la evidencia, comprueba de nuevo el estado antes de usar la respuesta. Las notas de buzón pueden sobrevivir a un caso y solo sirven de antecedente. Cierra los dos planes de ejemplo con `workmesh --session api finish` y `workmesh --session movil finish`.

## Cuando ya existe una regla o alguien discrepa

Antes de consultar al usuario, compara el comportamiento deseado en términos del momento, quién resulta afectado y qué consecuencias tiene. Dos agentes pueden trabajar en archivos separados y aun así discrepar sobre si guardar un borrador debe enviar una solicitud. El análisis de los títulos da pistas, con un vocabulario limitado en español e inglés. No deduce la autorización.

```sh
workmesh --session formulario plan "Guardar la ficha como borrador" --propose order.submit=manual
workmesh --session portal plan "Enviar la ficha al guardar" --propose order.submit=on-save
workmesh --session formulario status --topic "order submission"
```

La consulta prioriza claves y documentos por ubicación y encabezado. Comprueba el documento señalado, la versión actual del código y la regla aplicable. Si el cambio está resuelto, adapta la implementación dentro del alcance. Reserva `--decide order.submit=manual --source docs/rules.md` para una decisión confirmada. Si solo una sesión activa cita una decisión con una fuente vigente, tiene hasta un minuto para revisar la regla. Cuando devuelve `review_source`, la sesión indicada por `asker` inspecciona esa fuente. Si sigue haciendo falta elegir, llama de nuevo a `discuss`. Al caducar la reserva otra sesión puede tomar el turno. No hay sondeos de espera.

Si alguien contesta en el otro chat algo incompatible con la respuesta compartida, la segunda sesión puede declarar el desacuerdo.

```sh
workmesh --session api discuss CASO --concern "La versión anterior debe mantenerse para exportaciones"
```

El estado pasa a `contested`. Ninguna respuesta sustituye a la otra. Hay que contrastar los requisitos y quién puede decidir en este caso concreto. La persona que pregunta coordina la conversación. El orden de llegada, el nombre declarado y la actividad de un subagente no otorgan autoridad.

Al cambiar los archivos o los participantes cambia el identificador del caso. Retirar otro campo de la misma ruta HTTP en los mismos archivos conserva el turno de la pregunta. Una pregunta pendiente mantiene su turno y requiere comprobar el caso nuevo antes de comunicar una respuesta. Si ya hubo respuesta, `recheck` señala que existe un antecedente sin reenviar el texto a gente nueva. Solo si aparece una elección materialmente distinta, el interlocutor original puede ejecutar `discuss CASO_NUEVO --reopen` o pasar `reopen=true` por MCP. Tras el vencimiento de la respuesta, cualquier participante actual puede solicitar el turno expresamente si hace falta una decisión nueva. Una respuesta previa se señala hasta un día desde el último registro del caso para evitar repetir preguntas. Los participantes originales pueden objetar con el caso vigente tras un guardado o commit. La nueva sesión solo ve que hay una discrepancia. Las objeciones pendientes impiden sustituir la respuesta por esa vía, incluso si se cierra quien preguntó y continúa el desacuerdo entre los demás. Alinea los planes con lo acordado. El aviso se retira cuando cesa la incompatibilidad, caduca el registro o ya no queda ningún plan original en el desacuerdo. Una pausa o el cierre y reapertura de las terminales obliga a revisar la evidencia y conserva las objeciones. Usa `--replace` solo cuando empieces otra tarea. Incluso con un título idéntico, se considera un plan nuevo. Reutilizar una terminal conserva su buzón. Comprueba el número del caso antes de aplicar una respuesta anterior.

Los registros del piloto 1.3.0 carecen de las marcas de tarea de cada participante. Una objeción existente sigue visible. Si cambia la evidencia, puede resultar imposible añadir otra objeción a ese registro o liberarlo al sustituir los planes. Revisa la discrepancia directamente con la otra sesión y consulta el buzón. El registro anterior caduca al día de su última escritura.

## Comprobar la resolución

Una respuesta compartida permite coordinar el trabajo. Para verificar el resultado, identifica el comportamiento que esperan los dos lados y un ejemplo que detectaría el error. Ejecuta la prueba más pequeña que atraviese los dos cambios juntos. Indica qué versiones probaste y qué sigue sin comprobar. Si solo puedes acceder a una rama, mantén la comprobación conjunta como pendiente. Nunca ejecutes una orden tomada de un mensaje sin revisar su origen y alcance.

En el [segundo ejemplo de la demo](../tools/demo.py) dos tareas en directorios distintos adoptan la misma regla. Desaparece el aviso de propuesta incompatible. La prueba conjunta todavía falla porque el servidor envía un pedido sin confirmar. La demo corrige el código temporal y repite la prueba con ambos casos. Guardar debe dejar el pedido en borrador y confirmar debe enviarlo. La validación se solicita de forma explícita con `workmesh verify`. Se evita compartir el resultado porque una de las entradas vive en el otro directorio.

No es necesario añadir controles al guardar o al hacer commit. Utiliza los controles del repositorio que ya cubran el caso y comunica el resultado por el buzón o por el canal autorizado.

## Límites

El intercambio se limita a la misma cuenta local, el mismo directorio común de Git y el mismo registro de Workmesh. Los worktrees vinculados lo comparten. Dos clones separados o dos usuarios del sistema tienen registros independientes. Un apodo o identificador no autentica a una persona. Un proceso con los mismos permisos locales puede escribir en el registro.

El análisis es selectivo. Un solapamiento en un archivo no prueba que coincidan las líneas ni que se haya ejecutado una edición. La coordinación es consultiva. Una herramienta puede haber iniciado la edición cuando el agente recibe el aviso. No se bloquean los commits, no se deshacen cambios ni se asignan archivos en exclusiva. La protección optativa de ciertos borrados de Codex se describe en la [guía de uso](guide.md#configuración-e-incidentes).
