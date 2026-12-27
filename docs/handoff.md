# Entrega de Workmesh 1.3.1

## Empezar a trabajar

Consulta [cómo interpreta el origen de los mensajes](origins.md). Un directorio Git común y un registro local compartido permiten coordinar turnos. Un servidor vinculado en T3 puede tener otro registro. Usa `workmesh doctor` para distinguirlos. Dentro de un mismo registro, [este ejemplo](coordination.md) muestra qué ocurre cuando dos personas discrepan.

En el equipo piloto quedó instalada la versión de usuario para Codex, Claude Code y Antigravity, con el perfil adicional de Antigravity y el servidor MCP de entorno de T3. Los cinco eventos de Workmesh de Codex estaban habilitados y de confianza. En clientes nuevos los eventos y la skill aportan el contexto inicial. Las sesiones que estaban abiertas pueden seguir usando el catálogo anterior. Si falta la herramienta `workmesh_discuss`, el mismo flujo está disponible desde la terminal.

| Situación | Siguiente acción |
|---|---|
| Coinciden tareas de varias terminales | [Cómo avisar y resolver una duda una sola vez](coordination.md). |
| Se incorpora otro agente | Consultar `workmesh status` y declarar el objetivo sin datos privados. |
| Cambia la interfaz de un módulo | Pedir `workmesh impact RUTA --deep` y empezar por las pruebas propuestas para los consumidores afectados. |
| Alguien propone eliminar una función | Consultar `workmesh inspect RUTA --symbol NOMBRE --deep`. Revisar además código dinámico, contratos externos y actividad concurrente. |
| La respuesta indica que quedan archivos pendientes | Ejecutar `workmesh index` bajo demanda. La cobertura puede seguir siendo parcial por exclusiones, tamaño o sintaxis. |
| Se quiere ver un ejemplo sin tocar el proyecto | Ejecutar `python3 -IBS tools/demo.py` desde las fuentes. |

## Alcance comprobado

El registro local comparte planes, decisiones, mensajes, avisos y resultados opcionales de validación. Cubre varios procesos en un directorio, ramas y worktrees de un mismo repositorio. La consulta ampliada encuentra relaciones a través de alias, reexportaciones, llamadas de API, cambios de contrato y tipos. La [verificación](verification.md) separa las pruebas automáticas, las sesiones autenticadas y las mediciones del piloto.

**Límites actuales.** El agente tiene que declarar la intención para que sea conocida. La actividad reciente caduca y puede corresponder a una sesión interrumpida. Los avisos son inferencias cuando solo existe evidencia de código. Las ramas dependen de las referencias disponibles en el equipo y las PR requieren una captura autorizada. El análisis estático tiene límites por lenguaje. Las sugerencias de pruebas son candidatas y respetan el proceso existente.

**Otros entornos.** En Linux se comprobó el núcleo en un contenedor aislado. Una referencia sintética cruzó en ambos sentidos entre macOS y Linux. Se puede [cotejar una cita](relay.md) entre clones. La sincronización de sesiones entre equipos queda fuera de esa operación. La [prueba portátil para Windows](windows.md) requiere ejecución en un Windows autorizado. El perfil aislado de Antigravity sin credenciales permitió iniciar el protocolo. La comprobación autenticada se realizó en T3.

En el piloto de macOS las tres plataformas consiguieron consultar Workmesh 1.3 en sesiones nuevas de T3. Se comprobó el acceso a la guía desde Codex aun cuando su catálogo inicial la había omitido. Una conexión anterior de T3 devolvió HTTP 404 al inicializar MCP. Si ocurre, la [alternativa por terminal](clients.md#mcp-y-t3) permite seguir con la identidad original. [El informe](verification.md) separa los ensayos en perfiles temporales de la observación de sesiones reales. Los clientes que ya estaban abiertos pueden conservar el catálogo anterior. Si falta una herramienta, el ejecutable de usuario ofrece la misma operación desde el directorio del proyecto.

## Próxima comprobación útil

Al iniciar un hilo nuevo, verificar en el cliente concreto la presentación del aviso y el canal observado con una entrada desde móvil y otra desde escritorio. Comparar el registro del equipo que ejecuta cada sesión. Para trabajar desde un servidor Windows sería necesaria una sesión POSIX compatible o una adaptación nativa verificada. Antes de sincronizar entre equipos, definir un intercambio autenticado de datos mínimos y cómo se resuelven desacuerdos cuando un equipo está desconectado. Evitar replicar la base privada o los historiales de terminal.

## Mantenimiento

[Instalación, actualización y retirada](clients.md) · [Operación y recuperación](guide.md) · [Arquitectura](architecture.md) · [Auditoría y fuentes](sources.md)

El instalador conserva la memoria local al desinstalar. En T3 se retira el registro por separado. El código del complemento se entrega en su propia carpeta y en los paquetes reproducibles de `dist/`. En el equipo piloto se conservaron los ZIP de referencia 1.0, 1.1, 1.2 y 1.3.0. El código de Workmesh tiene su propio repositorio privado. La aplicación piloto queda fuera de la distribución.

## Mejoras recomendadas

1. Medir en otros proyectos qué alias siguen sin resolver. Priorizar un lector opcional del compilador para los lenguajes con más omisiones. Mantenerlo fuera de los eventos de edición.
2. Contrastar los candidatos con el listado de pruebas de cada ejecutor cuando esté disponible y autorizado. Conservar la decisión del proyecto sobre qué comprobaciones son obligatorias.
3. Probar en Windows nativo antes de recomendar la instalación en ese entorno. En Linux verificar también cada cliente interactivo. Medir omisiones con un segundo proyecto y con casos que no compartan vocabulario.
