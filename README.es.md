# Phoenix MCP Pro

[English](README.md) | **Español** | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro es [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) sin los límites del Marketplace de Home Assistant. Es la misma integración, compilada a partir del mismo código, con las mismas claves de acceso, permisos, reglas de MESA y aprobaciones. Pro añade las herramientas que el Marketplace no permite, como editar YAML y archivos.

Cada herramienta de Pro depende de su propia capacidad. Está en Denegar hasta que la cambies, salvo en una clave cuya Persona la incluye, donde empieza en Confirmar.

## Qué añade Pro

- Cambia configuration.yaml y los archivos YAML que incluye, por completo o una clave cada vez, y crea y reemplaza archivos de texto para tarjetas personalizadas, temas y plantillas. Cada cambio se puede restaurar desde Cambios.
- Cambia los archivos de dispositivos ESPHome mediante el Device Builder: edítalos, créalos, restáuralos, archívalos y renómbralos, añade componentes y automatizaciones, y guarda valores en el secrets.yaml de ESPHome. El valor de un secreto lo escribes tú al aprobar, nunca el agente.
- Cambia automatizaciones, scripts y escenas en archivos que incluye configuration.yaml.
- Cambia la ubicación de tu casa, la zona horaria, el país, la moneda, el idioma y el sistema de unidades. Cada cambio espera tu aprobación.
- Más reparaciones de Salud para hallazgos que requieren editar YAML, como excluir del registrador una entidad que genera demasiados datos, quitar redes de confianza o mover una contraseña a secrets.yaml.
- Mantén en marcha una respuesta de Agent Chat mientras su página está oculta.
- Captura los registros de depuración de todas las integraciones, para las claves de acceso a las que permitas leerlos.

## Instalación

Pro sustituye a la edición del Marketplace; no se pueden instalar las dos a la vez. Tus claves de acceso, ajustes e historial se conservan, porque Home Assistant los guarda por separado de los archivos de la integración.

1. En el Marketplace, abre Phoenix MCP y desinstálalo. No elimines la integración Phoenix MCP en Configuración > Dispositivos y servicios.
2. En el Marketplace, abre **Añadir desde enlace**, introduce `https://github.com/leecaochang/Phoenix-MCP-Pro` como **Enlace de GitHub** y selecciona **Añadir**. Si el Marketplace pide el tipo, elige **Integración**. Añadirlo requiere una conexión con GitHub, que Home Assistant te pide al seleccionar **Añadir**.
3. Instala Phoenix MCP Pro y después reinicia Home Assistant.

Configuración > General > Acerca de, en el panel de Phoenix, muestra qué edición se está ejecutando. Si instalas Pro sin desinstalar antes Phoenix MCP, Pro genera una reparación en Home Assistant: el Marketplace sigue mostrando la edición del Marketplace, así que su próxima actualización sustituiría a Pro.

Para volver atrás, desinstala Phoenix MCP Pro en el Marketplace e instala Phoenix MCP de nuevo. Los permisos concedidos a las capacidades de Pro se eliminan. Si vuelves a Pro, las claves que siguen en una Persona que las incluye las recuperan en Confirmar, y el resto empieza en Denegar.

## Versiones

Pro se publica junto con Phoenix MCP y lleva la misma versión. Una corrección que solo necesita Pro añade un cuarto número, como 2.4.0.1.

## Documentación e incidencias

La Guía dentro del panel documenta ambas ediciones; las páginas y secciones que necesitan Pro están marcadas con PRO. Informa aquí de las incidencias con las herramientas propias de Pro, y de todo lo demás en [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
