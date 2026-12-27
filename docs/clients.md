# Instalación y clientes

## Ruta habitual en macOS y Linux

El [ensayo nativo de Windows](windows.md) tiene instrucciones propias. Los paquetes alternativos usan procesos y rutas POSIX.

Los tres clientes usan el mismo ejecutable y comparten estado solo si trabajan con el mismo directorio común de Git. Elige una vía de registro de hooks por cliente.

| Componente | Perfil habitual del usuario | Qué añade Workmesh |
|---|---|---|
| Ejecutable | `~/.local/bin/workmesh` | Lanzador con el intérprete absoluto, Python aislado y la versión instalada |
| Versiones y recibo | `~/.local/share/workmesh/` | Código de la distribución, huellas de propiedad y metadatos para revertir cambios |
| Codex | `~/.codex/hooks.json` y `~/.agents/skills/workmesh/` | Inicio, prompt, antes y después de editar, cierre y skill |
| Claude Code | `~/.claude/settings.json` y `~/.claude/skills/workmesh/` | Los mismos cinco eventos sobre sus herramientas de edición y su skill |
| Antigravity | `~/.gemini/config/hooks.json` y `~/.gemini/config/skills/workmesh/` | Grupo `workmesh` para inicio, invocación, antes y después de una edición y su skill |
| Datos | `~/.local/state/workmesh/<proyecto>/ledger.db` | Registro local, mensajes, firmas, avisos y caché del proyecto |

En la carpeta de la distribución puedes elegir clientes, simular la escritura o ampliar una instalación existente. Omite `--clients` en una instalación nueva para incluir los tres. Una actualización mantiene los clientes ya registrados.

```sh
python3 -IBS setup.py install --clients codex claude --dry-run
python3 -IBS setup.py install --clients codex claude
python3 -IBS setup.py update --clients antigravity --linked-antigravity
python3 -IBS setup.py status
```

La opción `--project` limita Workmesh a los proyectos Git que indiques y a todos sus worktrees. En cualquier otro repositorio de la cuenta los hooks no responden, no se crea ningún registro y la CLI y el servidor MCP rechazan la consulta. Una actualización conserva el límite. Si vuelves a usar `--project`, la lista nueva sustituye a la anterior. Para quitarlo, desinstala y vuelve a instalar. `status` muestra los proyectos permitidos en `projects`.

```sh
python3 -IBS setup.py install --project ~/Documents/mi-proyecto
```

La opción `--claude-profile` añade otras cuentas de Claude que usan su propia `CLAUDE_CONFIG_DIR`. En T3 es el campo **Config folder** de cada cuenta. Sin esa opción, las sesiones de esas cuentas trabajan sin avisos y las demás no las ven. Indica la carpeta de cada cuenta. Una actualización las conserva.

```sh
python3 -IBS setup.py update --claude-profile ~/.claude_personal
```

La opción `--linked-antigravity` incluye únicamente perfiles locales en `~/.t3/userdata/providers/antigravity/<id>/config` con un enlace verificable a la configuración MCP global de Antigravity. En Windows T3 copia ese archivo, y la prueba es que `skills.json` incluya la carpeta global de skills. Registra los hooks y, fuera de Windows, la skill, sin leer los valores del servidor ni cambiar ese enlace. Guarda los perfiles elegidos para futuras actualizaciones y su retirada. Los perfiles autónomos, otros usuarios o directorios personalizados requieren su propia instalación. Un nombre de perfil comercial no identifica necesariamente la carpeta de configuración activa.

## Activar y comprobar

1. Abre una sesión nueva desde un proyecto Git. Verifica `workmesh doctor`. El resultado sano incluye `database=ok` y `journal=wal`. Los clientes enumerados han dejado registros, aunque ya estén cerrados.
2. En Codex revisa en `/hooks` las entradas cuyo comando termina en `workmesh hook codex`. Comprueba el ejecutable y autoriza únicamente las que reconozcas. Si están marcadas como `untrusted` o `modified`, su descubrimiento aún no prueba ejecución. Workmesh no escribe la base de confianza. [Guía de hooks de Codex](https://developers.openai.com/codex/hooks/).
3. En Claude Code confirma la carga de hooks en `/hooks`. Usa el perfil que contiene el registro. En Antigravity confirma que aparece la skill `workmesh` y que el evento de inicio da un identificador. La respuesta contextual se entrega en `SessionStart` o en `PreInvocation`. No hay un evento de cierre equivalente entre los cuatro que usa este adaptador. [Claude Code](https://code.claude.com/docs/en/hooks) y [Antigravity](https://antigravity.google/docs/hooks/).
4. Desde otra terminal ejecuta `workmesh status`. Debe aparecer el cliente activo. Una prueba real consiste en declarar dos contratos incompatibles en dos terminales y verificar un aviso con [este recorrido](guide.md#dos-terminales).

Si no se encuentra el ejecutable, usa `~/.local/bin/workmesh`. La instalación respeta el PATH y no edita archivos del shell. Si cambias de intérprete, vuelve a ejecutar `python3 -IBS setup.py update` con el intérprete nuevo.

**Cuando la skill falta en el catálogo inicial de Codex.** El cliente [limita el espacio que dedica a la lista inicial](https://developers.openai.com/codex/skills/#context-budget-for-the-initial-skill-list). Puede reconocer una skill habilitada sin incluirla en el contexto del agente. En la instalación de usuario, Workmesh indica al agente la ruta `~/.agents/skills/workmesh/SKILL.md` en el contexto de inicio cuando hay espacio. Solo hace falta consultarla para coordinar. El paquete nativo usa su propia skill. No hace falta aumentar el presupuesto global.

## MCP y T3

Cada entorno se configura por separado. Si dos personas escriben desde varios dispositivos, [comprueba el origen y el alcance del registro](origins.md). La consulta al ejecutable local de T3 es opcional y se desactiva con `WORKMESH_T3_ORIGIN=0`. El complemento no cambia los permisos de los equipos enlazados.

El servidor de ocho herramientas se inicia con `workmesh mcp` por entrada y salida estándar. Fija el contexto al directorio de inicio del proceso. Abrirlo en la raíz de un Git distinto cambia la identidad del proyecto. Si el host lo arranca fuera de un checkout, las llamadas de proyecto fallan de forma explícita. No acepta un parámetro para leer otra ruta.

En T3 se registra una vez el servidor de entorno `workmesh` con la herramienta de administración `t3_mcp_server_update`. Usa como comando la ruta absoluta resuelta de `~/.local/bin/workmesh`, argumentos `["mcp"]` y arranque bajo demanda. El registro se comprueba mediante `t3_mcp_servers_read` y desde una sesión nueva con `workmesh_status`. Las sesiones anteriores pueden conservar su catálogo inicial. El instalador local no edita la configuración de servidores de T3.

Si una sesión nueva aún no ofrece `workmesh_discuss`, consulta el registro con `t3_mcp_servers_read`. Para actualizar el catálogo de T3 se puede volver a registrar el mismo servidor mediante `t3_mcp_server_update` conservando comando, argumentos y entorno, con la marca de esquema `WORKMESH_MCP_SCHEMA=1.3` en `env`. La marca distingue el registro del anterior en el host. No altera la configuración de ningún proyecto ni es necesaria para el ejecutable. Comprueba que en una sesión nueva aparezcan `workmesh_discuss` con `concern`, `speaker` y `channel`, la propiedad `alias` en `workmesh_plan` y `peer_branches` en `workmesh_status`. Mientras una sesión conserve el catálogo anterior, usa `workmesh --actor ID discuss CASO` en el checkout afectado.

**Si la conversación ya estaba abierta al actualizar.** En la prueba una conexión anterior recibió HTTP 404 al iniciar MCP. Conserva la tarea y usa `workmesh --actor ID status --quick` en la misma copia con la identidad de esa sesión. Usa `workmesh --actor ID inbox` para consultar respuestas. Comprueba el estado antes de repetir una escritura cuyo resultado desconozcas. Una conversación nueva actualiza el catálogo y recibe su propia identidad. No reutilices en ella el ID de la anterior.

La vía de instalación de usuario añade CLI, hooks y skills. En otros hosts que necesiten MCP, configura su cliente de escritorio para lanzar el mismo ejecutable con el argumento `mcp` en el checkout, o elige el paquete nativo. Evita agregar un segundo servidor si el host ya lo suministra. Las llamadas disponibles son `workmesh_status`, `workmesh_plan`, `workmesh_discuss`, `workmesh_send`, `workmesh_inbox`, `workmesh_ack`, `workmesh_impact` y `workmesh_inspect`.

## Paquetes nativos alternativos

Genera las carpetas con `python3 -IBS tools/pack.py` o extrae el ZIP del cliente en una ruta estable. Los paquetes nativos incluyen núcleo, adaptador, MCP y skill. El instalador completo añade además un ejecutable estable en el PATH del usuario.

| Cliente | Desde la raíz de la distribución de fuentes | Verificación |
|---|---|---|
| Codex | `codex plugin marketplace add "$PWD/dist"` y `codex plugin add workmesh@workmesh-local` | `codex plugin list --marketplace workmesh-local --json` y revisión en `/hooks` |
| Claude Code | `claude --plugin-dir "$PWD/dist/plugins/claude"` para esa sesión | `claude plugin validate --strict --json dist/plugins/claude` |
| Antigravity | `agy plugin install "$PWD/dist/plugins/antigravity"` | `agy plugin list --json` y `agy plugin validate dist/plugins/antigravity --strict --json` |

El ZIP de Codex tiene la carpeta del catálogo y `plugins/codex`. Pasa a `marketplace add` la carpeta extraída que contiene ambas. El ZIP de los otros clientes tiene el manifiesto en su raíz. Las versiones nativas usan `python3` del PATH del host. Para retirar el paquete usa `codex plugin remove workmesh@workmesh-local` seguido de `codex plugin marketplace remove workmesh-local`, omite `--plugin-dir` en Claude o ejecuta `agy plugin uninstall workmesh` según corresponda.

## Actualizar desde una versión anterior

La versión 1.5 reconoce el [aparato que envió cada mensaje de T3](origins.md#qué-aparato-envió-el-mensaje) y consulta el canal también en Windows.

La versión 1.4 añade `--project` y `--claude-profile`, y admite en Windows los perfiles que Codex comparte en modo lectura con su entorno aislado. Una instalación sin esa opción sigue activa en todos los repositorios de la cuenta.

En 1.3.1 cada worktree vuelve a comprobar sus propias pruebas opcionales. Los resultados anteriores caducan para la reutilización sin borrar el registro de sesiones. Se conserva la misma interfaz MCP de 1.3.

La versión 1.3 añade [revisión conjunta y avisos selectivos](coordination.md#cuándo-investigar-antes-de-avisar), [reglas con fuente](guide.md#reglas-con-una-fuente-vigente) y [referencias entre clones](relay.md). La interfaz de ocho herramientas se conserva. El registro local conserva las decisiones y recalcula las firmas de análisis antiguas a demanda. `relay` es una operación explícita de la CLI.

La versión 1.2 añadió [avisos y consultas](coordination.md). Conserva los eventos, el registro de la versión 1.1 y la ruta del lanzador. Una terminal que ya estaba abierta puede conservar instrucciones o herramientas antiguas. Inicia otra conversación para cargar el conjunto completo. Una terminal inactiva recibe novedades cuando produce el siguiente evento compatible.

Actualiza desde la carpeta de fuentes con el mismo intérprete y la misma cuenta que usaste al instalar. El instalador recupera la selección de clientes y perfiles de su recibo. El comando del hook se mantiene si la ruta del lanzador no cambia. Comprueba la confianza con el propio cliente. Los procesos MCP ya iniciados pueden conservar la versión anterior hasta abrir otra sesión. Una sesión nueva debe admitir `deep` en las herramientas de impacto e inspección y en la de estado.

Si vienes de la versión 1.0, en el primer acceso al registro se retiran los datos de análisis del lector anterior y se conservan las sesiones, declaraciones, mensajes y huellas de edición válidas. No hace falta borrar la base ni volver a registrar las herramientas. Usa `workmesh doctor` para comprobar la versión de la CLI. Si quieres anticipar la primera lectura amplia, ejecuta `workmesh index` una vez en el proyecto que vayas a usar.

## Actualizar y desinstalar

Desde una copia del código fuente, nueva para actualizar o la instalada para retirar, usa las siguientes operaciones.

```sh
python3 -IBS setup.py update --dry-run
python3 -IBS setup.py update
python3 -IBS setup.py status
```

Para retirar la instalación global en T3, quita primero el servidor de entorno mediante `t3_mcp_server_update` con `name="workmesh"` y `server=null`. Comprueba la ausencia con `t3_mcp_servers_read`. El procedimiento local para retirar CLI y adaptadores es independiente.

```sh
python3 -IBS setup.py uninstall --dry-run
python3 -IBS setup.py uninstall
```

El recibo guarda huellas, estructura y espacios del JSON original. Evita guardar una segunda copia de configuraciones con secretos. Se compara cada configuración con los mismos bytes usados para incorporar los hooks y se vuelve a comprobar justo antes de escribir. Si hay un error controlado, el instalador revierte los archivos que siguen tal como los dejó. Un archivo que aparezca durante la creación se conserva. Para archivos existentes sigue habiendo un intervalo mínimo entre la última comprobación y el reemplazo. Evita editar la misma configuración durante ese instante. Cuando ya no puede reconstruirse el formato original, el JSON se vuelve a serializar preservando el contenido ajeno. Un conflicto de propiedad o un enlace inesperado detiene la operación. Un corte brusco entre archivos puede necesitar recuperación manual del instalador. Las versiones anteriores se mantienen hasta la retirada.

La desinstalación conserva el registro privado para permitir reinstalación y continuidad. Si quieres retirarlo también, cierra primero los clientes y guarda o mueve fuera de la ruta únicamente el directorio del proyecto identificado por `doctor`. Las bases de datos no se borran en automático. El código fuente, los ZIP que hayas copiado y los registros que administre otro host conservan su propio ciclo de vida.
