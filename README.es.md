# Phoenix MCP Pro

[English](README.md) | **Español** | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro es [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) sin las restricciones del Marketplace de Home Assistant. Es la misma integración, compilada a partir del mismo código, con las mismas claves de acceso, permisos, barreras de protección y aprobaciones.

## Qué añade Pro

- Cambia configuration.yaml y los archivos YAML que incluye, por completo o una clave cada vez, y crea y reemplaza archivos de texto para tarjetas personalizadas, temas y plantillas. La mayoría de los cambios se pueden restaurar desde Cambios.
- Cambia los archivos de dispositivos ESPHome mediante el Device Builder: edítalos, créalos, restáuralos, archívalos y renómbralos, añade componentes y automatizaciones, y guarda valores en el secrets.yaml de ESPHome. El valor de un secreto lo escribes tú al aprobar, nunca el agente.
- Cambia automatizaciones, scripts y escenas en archivos que incluye configuration.yaml.
- Cambia la ubicación de tu casa, la zona horaria, el país, la moneda, el idioma y el sistema de unidades. Cada cambio espera tu aprobación.
- Más reparaciones de Salud para hallazgos que requieren editar YAML, como excluir del grabador una entidad que genera demasiados datos, quitar redes de confianza o mover una contraseña a secrets.yaml.
- Reinstala una integración desde el Marketplace en su versión instalada, para reparar archivos que faltan o están dañados. Cada reinstalación espera tu aprobación.
- Mantén en marcha una respuesta de Agent Chat mientras su página está oculta.
- Captura los registros de depuración de todas las integraciones, para las claves de acceso a las que permitas leerlos.

## Instalación

Pro sustituye a la edición del Marketplace; no se pueden instalar las dos a la vez. El Marketplace solo desinstala Phoenix MCP después de que elimines su integración. Al eliminar la integración se revocan tus claves de acceso y se quitan tus cuentas de proveedores de IA. También se borran los ajustes de la revisión de salud, el agente de voz, Assist, las tareas de IA y el proveedor de decisiones. Las barreras de protección, los demás ajustes, los registros y el historial de cambios se conservan, y Pro los recupera.

Si no has instalado la edición del Marketplace, ve directamente al paso 3.

1. En Configuración > Dispositivos y servicios, elimina la integración Phoenix MCP.
2. En el Marketplace, abre Phoenix MCP y desinstálalo.
3. En el Marketplace, abre **Añadir desde enlace**, introduce `https://github.com/leecaochang/Phoenix-MCP-Pro` como **Enlace de GitHub** y selecciona **Añadir**.
4. Instala Phoenix MCP Pro y después reinicia Home Assistant.
5. En Configuración > Dispositivos y servicios, añade Phoenix MCP. Después vuelve a añadir tus cuentas de proveedores de IA y crea una clave de acceso nueva para cada aplicación.

Configuración > General > Acerca de, en el panel de Phoenix, muestra qué edición se está ejecutando.

Para volver atrás, elimina la integración, desinstala Phoenix MCP Pro en el Marketplace e instala Phoenix MCP. Después reinicia Home Assistant, añade la integración y vuelve a configurar tus cuentas y claves.

## Versiones

Pro se publica junto con Phoenix MCP y lleva la misma versión. Una corrección que solo necesita Pro añade un cuarto número, como 3.0.0.1.

## Documentación e incidencias

La Guía dentro del panel documenta ambas ediciones; las secciones que necesitan Pro están marcadas con PRO. Informa aquí de las incidencias con las herramientas propias de Pro, y de todo lo demás en [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
