# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | **Français** | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro est [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) sans les limites du Marketplace de Home Assistant. C’est la même intégration, construite à partir du même code, avec les mêmes clés d’accès, autorisations, règles MESA et approbations. Pro ajoute les outils que le Marketplace n’autorise pas, comme la modification du YAML et des fichiers.

Chaque outil Pro dépend de sa propre capacité. Elle est réglée sur Refuser jusqu’à ce que vous la changiez, sauf pour une clé dont la personnalité l’inclut : elle commence alors sur Confirmer.

## Ce que Pro ajoute

- Modifiez configuration.yaml et les fichiers YAML qu’il inclut, en entier ou une clé à la fois, et créez et remplacez des fichiers texte pour les cartes personnalisées, les thèmes et les modèles. Chaque modification peut être restaurée depuis Modifications.
- Modifiez les fichiers d’appareils ESPHome via le Device Builder : modifiez-les, créez-les, restaurez-les, archivez-les et renommez-les, ajoutez des composants et des automatisations, et enregistrez des valeurs dans le secrets.yaml d’ESPHome. La valeur d’un secret est saisie par vous lors de l’approbation, jamais par l’agent.
- Modifiez les automatisations, scripts et scènes dans les fichiers inclus par configuration.yaml.
- Modifiez l’emplacement de votre domicile, le fuseau horaire, le pays, la devise, la langue et le système d’unités. Chaque modification attend votre approbation.
- Davantage de réparations dans Santé pour les constats qui nécessitent une modification YAML, comme exclure de l’enregistreur une entité trop bavarde, supprimer les réseaux de confiance ou déplacer un mot de passe dans secrets.yaml.
- Gardez une réponse d’Agent Chat en cours pendant que sa page est masquée.
- Capturez les journaux de débogage de toutes les intégrations, pour les clés d’accès que vous autorisez à les lire.

## Installation

Pro remplace l’édition Marketplace ; les deux ne peuvent pas être installées côte à côte. Vos clés d’accès, paramètres et historique sont conservés, car Home Assistant les stocke séparément des fichiers de l’intégration.

1. Dans le Marketplace, ouvrez Phoenix MCP et désinstallez-le. Ne supprimez pas l’intégration Phoenix MCP dans Paramètres > Appareils et services.
2. Dans le Marketplace, ouvrez **Ajouter grâce à un lien**, saisissez `https://github.com/leecaochang/Phoenix-MCP-Pro` dans **Lien GitHub**, puis sélectionnez **Ajouter**. Si le Marketplace demande le type, choisissez **Intégration**. L’ajout nécessite une connexion GitHub, que Home Assistant vous demande lorsque vous sélectionnez **Ajouter**.
3. Installez Phoenix MCP Pro, puis redémarrez Home Assistant.

Paramètres > Général > À propos, dans le panneau Phoenix, indique quelle édition est en cours d’exécution. Si vous installez Pro sans désinstaller d’abord Phoenix MCP, Pro signale une réparation dans Home Assistant : le Marketplace affiche toujours l’édition Marketplace, et sa prochaine mise à jour remplacerait donc Pro.

Pour revenir en arrière, désinstallez Phoenix MCP Pro dans le Marketplace et réinstallez Phoenix MCP. Les autorisations accordées aux capacités de Pro sont supprimées. Si vous revenez à Pro, les clés qui utilisent encore une personnalité qui les inclut les retrouvent sur Confirmer, et les autres repartent de Refuser.

## Versions

Pro est publié en même temps que Phoenix MCP et porte la même version. Un correctif dont seul Pro a besoin ajoute un quatrième nombre, par exemple 2.4.0.1.

## Documentation et problèmes

Le Guide intégré au panneau documente les deux éditions ; les pages et sections qui nécessitent Pro sont marquées PRO. Signalez ici les problèmes liés aux outils propres à Pro, et tout le reste sur [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
