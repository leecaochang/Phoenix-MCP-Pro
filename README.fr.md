# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | **Français** | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro est [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) sans les restrictions du Marketplace de Home Assistant. C’est la même intégration, construite à partir du même code, avec les mêmes clés d’accès, autorisations, garde-fous et approbations.

## Ce que Pro ajoute

- Modifiez configuration.yaml et les fichiers YAML qu’il inclut, en entier ou une clé à la fois, et créez et remplacez des fichiers texte pour les cartes personnalisées, les thèmes et les modèles. La plupart des modifications peuvent être restaurées depuis Modifications.
- Modifiez les fichiers d’appareils ESPHome via le Device Builder : modifiez-les, créez-les, restaurez-les, archivez-les et renommez-les, ajoutez des composants et des automatisations, et enregistrez des valeurs dans le secrets.yaml d’ESPHome. La valeur d’un secret est saisie par vous lors de l’approbation, jamais par l’agent.
- Modifiez les automatisations, scripts et scènes dans les fichiers inclus par configuration.yaml.
- Modifiez l’emplacement de votre domicile, le fuseau horaire, le pays, la devise, la langue et le système d’unités. Chaque modification attend votre approbation.
- Davantage de correctifs dans Santé pour les constats qui nécessitent une modification YAML, comme exclure de l’enregistreur une entité trop bavarde, supprimer les réseaux de confiance ou déplacer un mot de passe dans secrets.yaml.
- Réinstallez une intégration depuis le Marketplace dans sa version installée, pour réparer des fichiers manquants ou endommagés. Chaque réinstallation attend votre approbation.
- Gardez une réponse d’Agent Chat en cours pendant que sa page est masquée.
- Capturez les journaux de débogage de toutes les intégrations, pour les clés d’accès que vous autorisez à les lire.

## Installation

Pro remplace l’édition Marketplace ; les deux ne peuvent pas être installées côte à côte. Le Marketplace ne désinstalle Phoenix MCP qu’une fois son intégration supprimée. La suppression de l’intégration révoque vos clés d’accès et retire vos comptes de fournisseurs d’IA. Elle efface aussi les paramètres du bilan de santé, de l’agent vocal, d’Assist, des tâches d’IA et du fournisseur de décisions. Les garde-fous, les autres paramètres, les journaux et l’historique des modifications sont conservés, et Pro les reprend.

Si vous n’avez pas installé l’édition Marketplace, passez à l’étape 3.

1. Dans Paramètres > Appareils et services, supprimez l’intégration Phoenix MCP.
2. Dans le Marketplace, ouvrez Phoenix MCP et désinstallez-le.
3. Dans le Marketplace, ouvrez **Ajouter grâce à un lien**, saisissez `https://github.com/leecaochang/Phoenix-MCP-Pro` dans **Lien GitHub**, puis sélectionnez **Ajouter**.
4. Installez Phoenix MCP Pro, puis redémarrez Home Assistant.
5. Dans Paramètres > Appareils et services, ajoutez Phoenix MCP. Ajoutez ensuite à nouveau vos comptes de fournisseurs d’IA et créez une nouvelle clé d’accès pour chaque application.

Paramètres > Général > À propos, dans le panneau Phoenix, indique quelle édition est en cours d’exécution.

Pour revenir en arrière, supprimez l’intégration, désinstallez Phoenix MCP Pro dans le Marketplace et installez Phoenix MCP. Redémarrez ensuite Home Assistant, ajoutez l’intégration et configurez à nouveau vos comptes et vos clés.

## Versions

Pro est publié en même temps que Phoenix MCP et porte la même version. Un correctif dont seul Pro a besoin ajoute un quatrième numéro, comme 3.0.0.1.

## Documentation et problèmes

Le Guide intégré au panneau documente les deux éditions ; les sections qui nécessitent Pro sont marquées PRO. Signalez ici les problèmes liés aux outils propres à Pro, et tout le reste sur [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
