# Windows nativo

**Comprobado en un equipo.** El 27 de diciembre de 2026 la versión 1.4.0 pasó la prueba portátil en Windows 11 Pro 10.0.26300 con CPython 3.13.11 y Git 2.46, y se instaló en un perfil real limitado a un proyecto. Dos sesiones reales de Claude Code, cada una con su cuenta, se detectaron. La segunda recibió `same-file` al editar el archivo que acababa de cambiar la primera. Otra sesión real recibió el nombre de una ya cerrada que había dejado la última versión. Las herramientas MCP respondieron desde T3.

Una sesión real de Antigravity en T3, con los hooks en su perfil, recibió su identificador y el aviso `same-file` tras editar un archivo de otra sesión.

**Pendiente.** Codex reconoce los cinco eventos, pero no los ejecuta hasta que la persona los aprueba en `/hooks`. Falta observar una sesión real de Codex. Una prueba en macOS, Linux o WSL no acredita ningún punto de esta guía.

**Coste observado.** Cada evento de edición tardó entre 0,7 y 1,4 segundos en ese equipo. En una edición hay dos, uno antes y otro después. Claude Code entrega al modelo el aviso previo junto con el resultado de la edición.

## Prueba sin instalar en la cuenta

El archivo `workmesh-windows-check-1.5.0.zip` reúne la guía, el programa de ensayo y su suma de comprobación. Extrae los tres archivos juntos antes de empezar. La huella dentro del ZIP permite comprobar la extracción. Para comprobar la procedencia del ZIP usa el recibo de la entrega obtenido por un canal de confianza.

Usa un equipo de pruebas autorizado, con CPython 3.13 o posterior y Git para Windows moderno en PATH. Trabaja como usuario normal, desde una carpeta local en disco fijo, fuera de OneDrive y unidades de red. El intérprete, Git y la distribución deben ser de confianza. Esta prueba no necesita cuenta de un modelo, conexión a GitHub, repositorio de trabajo ni privilegios de administrador.

En PowerShell, cambia a la carpeta extraída. Comprueba que la primera orden devuelve la huella del archivo `.pyz` que figura en `SHA256SUMS`. Si coincide, ejecuta la segunda orden.

```powershell
Get-FileHash .\Probar-Workmesh-1.5.0.pyz -Algorithm SHA256
py -3.13 -IBS .\Probar-Workmesh-1.5.0.pyz --require-windows
```

Si se usa el código fuente extraído, el último comando equivalente es `py -3.13 -IBS .\tools\portable_smoke.py --require-windows`. Si se usa otro intérprete compatible, ajusta el selector de Python. El archivo único incluye su copia del programa. No requiere instalar paquetes de Python.

El ensayo crea un perfil de prueba, comprueba desde un proceso hijo que es el perfil activo y solo entonces permite la instalación temporal. Crea un repositorio desechable con rutas acentuadas, dos directorios de trabajo y una segunda copia. Genera eventos sintéticos para los tres clientes y ejecuta los comandos inscritos en sus configuraciones. En Windows prueba las formas de `cmd.exe` y, cuando está disponible, Windows PowerShell para Codex. Comprueba también que se rechace un directorio temporal vacío con permisos de lectura abiertos. Lanza procesos de verdad y exige que se conserven el índice, los cambios sin preparar y los archivos de configuración previos. Prueba el servidor MCP, la pérdida del registro, los permisos y el rechazo de una unión de directorio a otra carpeta temporal. Retira la instalación temporal y comprueba la limpieza.

Un informe válido debe terminar con salida cero, `os=Windows`, `native_acl_and_junction=true`, `shared_read_profile=true`, cuatro sesiones, una pregunta, una objeción `contested`, ocho herramientas, `relay=match`, `project_scope=true`, `config_restored=true` y `cleanup=true`. Anota también las versiones y la arquitectura. Si falla, conserva el nombre del paso y la versión. Antes de compartir un diagnóstico revisa si aparecen rutas de usuario. No cambies permisos del perfil real para hacer pasar la prueba. El comprobador rechaza expresamente WSL y POSIX con `--require-windows`.

Para comprobar además una referencia creada en otra plataforma, ejecuta el mismo ensayo allí con `--export`. Entrega únicamente el objeto `packet` por un canal autorizado. En el segundo sistema introduce ese objeto como JSON UTF-8 por la entrada estándar con `--incoming`, manteniendo `--require-windows` en Windows. Comprueba `incoming_checked=true`. Ambas copias reconstruyen un historial sintético idéntico.

## Qué quedará pendiente tras el ensayo

1. Comprobar en el equipo Windows real el descubrimiento y la confianza de los hooks, la skill y las herramientas MCP de Codex, Claude Code y Antigravity. Las entradas del ensayo son sintéticas.
2. Observar en dos sesiones del mismo agente el aviso que ve cada persona, el turno para preguntar y una objeción. Repetir el cambio de canal en T3 sin inferir identidad.
3. Confirmar la actualización y desinstalación de cada perfil autorizado y comparar sus configuraciones. Un resultado de laboratorio no prueba que el usuario real tenga esos mismos permisos.

Hasta completar esas comprobaciones, el resultado cubre el programa y su perfil temporal en el sistema probado. Para probar los clientes se necesitan el paquete de fuentes completo y un perfil de prueba autorizado por separado.

## Comprobación de los clientes

Tras una [prueba nativa](../tools/portable_smoke.py) satisfactoria, usa ese perfil de prueba para comprobar el cliente real. El perfil y Git deben ser locales, sin enlaces, uniones o marcadores de archivo sin descargar. Los directorios privados se crean con los controles de acceso de Windows. El instalador comprueba propietario y permisos y rechaza sesiones elevadas. En la configuración de los clientes acepta que otra cuenta tenga acceso de lectura, como el grupo `CodexSandboxUsers` que añade Codex, y rechaza cualquier permiso de escritura, borrado o cambio de acceso. El registro de Workmesh sigue exigiendo acceso exclusivo. Nunca modifica permisos. Al reemplazar un archivo conserva un respaldo temporal local. Si Windows falla al moverlo y otro proceso ya ha creado una versión, no la sustituye. Conserva el archivo de recuperación con sufijo `.previous` en esa carpeta. Comprueba ambas versiones antes de intervenir. Si encuentra una configuración que no puede conservar de forma segura, se detiene.

```powershell
py -3.13 -IBS .\setup.py install --project C:\ruta\al\proyecto --dry-run
py -3.13 -IBS .\setup.py install --project C:\ruta\al\proyecto
py -3.13 -IBS .\setup.py status
```

En un proyecto Git de ensayo, el equivalente de `workmesh doctor` es

```powershell
py -3.13 -IBS "$HOME\.local\share\workmesh\start.py" doctor
```

El registro se ubica en `%LOCALAPPDATA%\Workmesh\state`. El lanzador aislado usa la ruta real del intérprete, sin cambiar PATH. Si el entorno permite MCP, el comando es el ejecutable absoluto de Python y los argumentos son `-IBS`, la ruta absoluta de `start.py` y `mcp`. En T3 administra ese registro mediante su herramienta de servidores. Comprueba cada entorno por separado. T3 da a Antigravity un perfil propio. Sin `--linked-antigravity`, sus sesiones consultan las herramientas MCP, pero no registran ediciones ni reciben avisos. Workmesh lee el canal y el aparato del mensaje mediante `%USERPROFILE%\.t3\bin\t3.cmd`, solo si nadie más puede modificar ese archivo.

Abre sesiones nuevas de los clientes que quieras usar. Comprueba la confianza y el evento de inicio en cada uno, las identidades distintas, el aviso al coincidir en el mismo archivo de ensayo y la pregunta única ante dos contratos incompatibles. Verifica la recepción en el otro buzón, el cierre y una sesión nueva. Distingue una respuesta del hook, su representación en pantalla y una decisión registrada. Actualiza o retira el perfil de ensayo con `py -3.13 -IBS .\setup.py update` o `py -3.13 -IBS .\setup.py uninstall`. La retirada conserva el registro. El paquete alternativo para cada cliente usa lanzadores POSIX. Para probar Windows usa las fuentes y el instalador.
