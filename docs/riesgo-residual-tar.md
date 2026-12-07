# Anexo E — riesgo residual de tar en el corte candidato

**Todos los avisos de esta tabla siguen pendientes y no se consideran aceptados.** En el frontend `ddd1b1b`, la ruta es `@capacitor/cli@8.6.3 → tar@7.5.24`, de desarrollo. El [registro de npm](https://www.npmjs.com/package/%40capacitor/cli?activeTab=versions) y los manifests consultados el 06/12/2026 muestran que `8.6.3` (última 8.x) y `9.1.0` declaran `tar ^7.5.3`; no se encontró una actualización compatible que incorpore 8.0.x. No se modificó el lockfile. Fuente de cada severidad/versión: `security-evidence/frontend-ddd1b1b/trivy-candidate.json`, Trivy 0.76.2, base 06/12/2026 01:12:45 UTC. No se reejecutó la auditoría.

El riesgo se materializa en el **pipeline de build/desarrollo** cuando una herramienta vulnerable consume un archivo no confiable, o cuando un proceso posterior confía en su salida. No se observó este paquete en el inventario npm de producción del candidato; eso no descarta impacto sobre artefactos compilados. No se verificó que todas las variantes de API estén en uso por GAM. Aplicar de forma provisional los controles de la última columna, sin tratarlos como parche:

| CVE (prefijo CVE-2026-) | Sev. / parche | Exposición y riesgo residual | Mitigación propuesta |
|---|---|---|---|
| 140229 | Alta / 8.0.0 | Descompresión: consumo de memoria antes del límite interno; posible interrupción del build. | Restringir origen/tamaño; límite externo de RAM. |
| 140230 | Alta / 8.0.0 | Extracción con jerarquías de enlaces costosas: agotamiento de memoria del proceso. | Solo archivos verificados; cuotas de memoria y tiempo. |
| 140231 | Alta / 8.0.0 | Listado o extracción comprimida: búfer y colas pueden crecer de forma desproporcionada. | No listar insumos desconocidos; cuotas independientes de memoria. |
| 140234 | Alta / 8.0.0 | Nombres no válidos interpretados distinto por el parser y el SO: caída o validación incorrecta. | Rechazar nombres malformados antes de procesar, en un runner aislado. |
| 140235 | Alta / 8.0.0 | Interpretación errónea de metadatos PAX: atributos no confiables; posible escritura no esperada. | No preservar rutas del archivo; procesar solo fuentes aprobadas en directorio descartable. |
| 140236 | Alta / 8.0.0 | Diferencias en el tratamiento de tamaños/metadatos: inspección inconsistente, incluso al reempaquetar. | No reempaquetar entradas externas; no confiar en un listado previo como única validación. |
| 140237 | Media / 8.0.0 | Inspeccionar con un parser y extraer con otro puede dejar pasar miembros no previstos. | Rechazar discrepancias y no promover salidas de archivos no verificados. |
| 140238 | Alta / 8.0.0 | Atributos falsos pueden sobrescribir archivos del workspace; en algunos entornos también comprometer etapas de instalación. | No restaurar cachés de procedencia ajena; runners limpios sin credenciales para procesar archivos. |
| 140239 | Alta / 8.0.0 | Un consumidor de listado/parser que confíe en destinos de enlaces podría acceder fuera del ámbito previsto. | No usar destinos leídos del listado para crear enlaces o resolver rutas del host. |
| 140240 | Alta / **8.0.2** | CPU o RAM agotadas por el procesamiento de rutas y cachés internas. | Cuotas externas para CPU/RAM y timeout del proceso; insumos verificados. |
| 140241 | Alta / 8.0.0 | Compresión no admitida por el runtime: excepción asíncrona puede detener el proceso. | Limitar formatos a los soportados y aislar fallos de importación. |
| 140244 | Alta / 8.0.0 | Enlace extraído fuera de su ámbito; el consumo posterior puede revelar archivos. | No seguir enlaces de una salida no confiable al copiar, servir o archivar. |
| 140245 | Alta / 8.0.0 | Validación insuficiente del destino de enlaces; posible referencia fuera del directorio de extracción. | Rechazar enlaces simbólicos de insumos no confiables; sin acceso a secretos del runner. |
| 140246 | Alta / 8.0.0 | Distinta interpretación de separadores en POSIX; referencia fuera del directorio autorizado. | Rechazar rutas/enlaces ambiguos y no reutilizar árboles extraídos como caché. |
| 140247 | Alta / 8.0.0 | Resolución de enlaces encadenados fuera del ámbito; exposición al consultar la salida. | No seguir cadenas de enlaces; salida aislada sin acceso al workspace de release. |
| 140248 | Alta / 8.0.0 | Aun sin preservar rutas, un enlace encadenado puede resolver fuera del destino. | No confiar solo en la opción por defecto; no aceptar enlaces de archivos externos. |
| 140249 | Alta / 8.0.0 | Una lectura o escritura posterior puede seguir un enlace de la extracción hacia el host. | Consumir solo archivos regulares comprobados dentro del directorio autorizado. |
| 140250 | Alta / 8.0.0 | Contención insuficiente de enlaces encadenados: exposición o cambios si otra etapa los sigue. | No promover salidas con enlaces a artefactos de compilación o publicación. |
| 140251 | Alta / 8.0.0 | Bloqueo indefinido de extracción asíncrona en POSIX. | Timeout de extracción y cancelación del job; sin reintentos ilimitados. |
| 140252 | Alta / 8.0.0 | Un error de extracción síncrona en streaming puede dejar la operación sin finalizar. | Timeout independiente y descarte de salidas parciales ante error. |

**Próxima decisión:** mantenimiento frontend debe seguir el rango de Capacitor y repetir instalación reproducible, build y SCA cuando pueda resolver por lo menos tar 8.0.2 (o una versión compatible con todos los parches publicados). Hasta entonces, limitar la preparación de artefactos a fuentes fijadas y separar los jobs que procesan archivos de las credenciales de publicación. Una excepción formal requiere aprobación explícita y plazo; este registro no la concede.
