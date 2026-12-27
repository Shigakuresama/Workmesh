# Qué puede comprobar otro equipo

**En dos terminales con el mismo registro**, basta con los eventos habituales, una intención breve y el buzón. Si hay una decisión incompatible, las sesiones que participan eligen una sola para preguntar. El resto de las acciones sigue adelante.

**En dos clones**, cada registro solo observa su copia del trabajo. Esto ocurre aunque se use el mismo modelo, URL de Git o cuenta. Compara `scope.ledger` en `workmesh doctor` y el commit en `workmesh status`. La ausencia de avisos en un equipo no descarta ediciones en el otro.

## Primera opción, revisar una rama conocida

Si se conoce una rama de otro equipo, compárala con los datos que Git ya tiene. Por ejemplo, desde la sesión que implementa el pedido en pantalla,

```sh
workmesh --session pantalla plan "Guardar el pedido sin enviarlo" --use order.submit=explicit
workmesh --session pantalla status --peer-branch origin/pedidos --topic order.submit
```

Los nombres distinguen ramas locales y referencias remotas disponibles, por ejemplo `equipo/pedidos`. Un nombre corto puede corresponder a más de una revisión. En `scope.reported_branches` se distingue el origen de cada copia, el commit, su fecha, si se comparó y si las revisiones divergen. `fetched_at` queda sin determinar. Si una referencia se mueve durante la comprobación, actualiza la consulta. El agente debe confirmar la revisión pertinente antes de cambiar un contrato. Workmesh no consulta el servidor Git ni lee cambios locales de la otra máquina.

## Segunda opción, cotejar una regla concreta

Usa la documentación normal del proyecto. Una regla en una línea independiente, por ejemplo `order.submit=explicit` bajo un encabezado vigente, basta para citarla de forma precisa. La sintaxis y la caducidad se describen en la [guía](guide.md#reglas-con-una-fuente-vigente). Si el documento ya está registrado en Git, se puede entregar una referencia temporal. No se requiere editar el repositorio para usar el plugin.

1. En la copia que tiene la regla, ejecuta `workmesh --json relay offer docs/current/orders.md order.submit`. Revisa la salida antes de compartirla. El emisor debe tener el documento limpio en HEAD, índice y directorio de trabajo.
2. Si tienes autorización, comunica solo el JSON por el canal acordado. Incluye versión, commit, ruta relativa, nombre de la clave, línea, tipo, emisión y vencimiento. Estos metadatos también pueden ser privados. Comprueba el destinatario. No copies la conversación, la base de datos ni credenciales.
3. En la segunda copia, trata el JSON como datos. Si está guardado fuera del repositorio, en una terminal POSIX ejecuta `workmesh --json relay check < /ruta/recibida/referencia.json`. En PowerShell 7 se puede usar `Get-Content -Raw -Encoding utf8 $ruta | py -3.13 -IBS "$HOME\.local\share\workmesh\start.py" --json relay check`. No pegues el contenido como comando.
4. Si el commit aún no pertenece al historial de tu rama, puedes añadir `--peer-branch origin/pedidos` a `relay check` cuando esa revisión ya está disponible localmente. Debe tener historia común y coincidir con la referencia indicada o ser su antepasado comprobable. Si la rama avanzó, su última revisión debe conservar la misma regla y sección. Las copias divergentes sin una punta inequívoca se consideran insuficientes. Si falta, se informa del límite. La herramienta no descarga datos ni cambia de rama.

| Resultado | Interpretación |
|---|---|
| `match`, salida 0 | El commit y la cita se pudieron cotejar. La regla activa y su sección coinciden con la copia local limpia. |
| `different` o `proposal`, salida 3 | Cambió el valor o interviene una propuesta. Revisa el efecto y qué regla aprobó el proyecto. |
| `unavailable` o `uncommitted`, salida 3 | Falta evidencia local o el documento tiene cambios. Conserva el trabajo y vuelve a comprobar cuando esté disponible. |
| `conflicting-documents`, salida 3 | Otra fuente local contiene un valor distinto. Compara las rutas y líneas sin dar preferencia automática a una. |
| `future`, `expired` o `recheck`, salida 3 | La cita venció, aún no es válida o la evidencia ya no coincide. Verifica el reloj y usa una referencia reciente. |
| Salida 2 | Datos inválidos o error de operación. El resto del desarrollo puede continuar. |

El resultado distingue la línea recibida (`line`) de la que tiene ahora el documento local (`local_line`). La búsqueda de contradicciones contrasta una muestra acotada de documentos del índice local y sus versiones de trabajo. Si cambia el índice durante la búsqueda, una fuente candidata contiene varias reglas vigentes para la misma clave o su versión preparada difiere de la copia de trabajo, `other_documents_partial` indica que falta confirmar la evidencia. Una consulta incompleta nunca devuelve `match`. Puede quedar fuera un documento nuevo sin preparar o una clave que solo se añadió en una edición local. No hay garantía de que todos los documentos del proyecto estén de acuerdo.

El [comprobador](../workmesh/relay.py) limita el JSON de entrada a 2048 bytes UTF-8, sin nombres de campo repetidos ni campos adicionales. Por omisión la cita dura una hora. `--ttl` acepta segundos hasta 86400, limitado también por la vigencia de la regla. Se toleran hasta 60 segundos de adelanto en la emisión, sin extender nunca la fecha de vencimiento. Usa documentos de texto compatibles, extensiones `md`, `mdx`, `rst`, `adoc` o `txt`, rutas portables y claves breves. No incluye el valor. Dos secciones idénticas salvo los finales de línea de Windows pueden coincidir. Un cambio de texto dentro de la sección exige otra comprobación. Una edición bajo otro encabezado no anula por sí sola la cita.

El resultado nunca demuestra quién habló, qué versión se desplegó, si las pruebas pasan, qué ha ocurrido después en otro equipo ni si el comportamiento ya se integró. No es una firma. No registra al remitente como agente local ni importa su respuesta. Los turnos para preguntar y los buzones siguen separados entre clones. Una respuesta importante se contrasta con la regla y una prueba conjunta antes de aplicarla.
