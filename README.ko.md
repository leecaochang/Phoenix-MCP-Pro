# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | [Polski](README.pl.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | **한국어** | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro는 Home Assistant 마켓플레이스의 제한이 없는 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP)입니다. 같은 코드로 빌드한 같은 통합 구성 요소이며, 액세스 키, 권한, MESA 규칙, 승인도 모두 같습니다. Pro는 YAML과 파일 편집처럼 마켓플레이스에서 허용하지 않는 도구를 추가합니다.

모든 Pro 도구는 각자의 기능 뒤에 있습니다. 이 기능은 직접 변경하기 전까지 접근 거부 상태이지만, 이 기능이 포함된 페르소나의 키에서는 확인으로 시작합니다.

## Pro가 추가하는 기능

- configuration.yaml과 여기에 포함된 YAML 파일을 전체 또는 키 단위로 변경하고, 사용자 지정 카드, 테마, 템플릿용 텍스트 파일을 만들고 교체합니다. 모든 변경은 변경 내역에서 복원할 수 있습니다.
- Device Builder를 통해 ESPHome 기기 파일을 변경합니다. 파일을 편집, 생성, 복원, 보관하고 이름을 바꾸며, 구성 요소와 자동화를 추가하고, ESPHome의 secrets.yaml에 값을 저장합니다. 비밀 값은 승인할 때 사용자가 직접 입력하며, 에이전트는 절대 입력하지 않습니다.
- configuration.yaml이 포함하는 파일의 자동화, 스크립트, 장면을 변경합니다.
- 집 위치, 시간대, 국가, 통화, 언어, 단위계를 변경합니다. 모든 변경은 승인을 기다립니다.
- YAML 편집이 필요한 발견 항목을 위한 추가 상태 점검 수리 항목. 예를 들어 기록이 너무 많은 엔티티를 레코더에서 제외하거나, 신뢰 네트워크를 제거하거나, 비밀번호를 secrets.yaml로 옮깁니다.
- 페이지가 숨겨져 있는 동안에도 Agent Chat 응답을 계속 실행합니다.
- 읽기를 허용한 액세스 키에 대해 모든 통합 구성 요소의 디버그 로그를 수집합니다.

## 설치

Pro는 마켓플레이스 에디션을 대체하며, 두 에디션을 함께 설치할 수는 없습니다. Home Assistant가 액세스 키, 설정, 기록을 통합 구성 요소의 파일과 별도로 저장하므로 그대로 유지됩니다.

1. 마켓플레이스에서 Phoenix MCP를 열고 제거합니다. 설정 > 기기 및 서비스에서 Phoenix MCP 통합 구성 요소는 삭제하지 마세요.
2. 마켓플레이스에서 **링크로 추가**를 열고 **GitHub 링크**에 `https://github.com/leecaochang/Phoenix-MCP-Pro`를 입력한 다음 **추가**를 선택합니다. 마켓플레이스에서 유형을 묻는 경우 **통합 구성 요소**를 선택합니다. 추가하려면 GitHub 연결이 필요하며, **추가**를 선택하면 Home Assistant가 연결을 요청합니다.
3. Phoenix MCP Pro를 설치한 다음 Home Assistant를 다시 시작합니다.

Phoenix 패널의 설정 > 일반 > 정보에서 실행 중인 에디션을 확인할 수 있습니다. Phoenix MCP를 먼저 제거하지 않고 Pro를 설치하면 Pro가 Home Assistant에 수리 항목을 띄웁니다. 마켓플레이스에 여전히 마켓플레이스 에디션이 표시되므로, 다음 업데이트가 Pro를 대체하기 때문입니다.

되돌리려면 마켓플레이스에서 Phoenix MCP Pro를 제거하고 Phoenix MCP를 다시 설치합니다. Pro 기능에 대한 허용은 삭제됩니다. Pro로 다시 돌아오면, 해당 기능이 포함된 페르소나를 계속 사용하는 키는 확인으로 다시 받고, 나머지는 접근 거부로 시작합니다.

## 버전

Pro는 Phoenix MCP와 함께 출시되며 같은 버전을 사용합니다. Pro에만 필요한 수정은 2.4.0.1처럼 네 번째 숫자를 추가합니다.

## 문서 및 문제

패널 안의 가이드는 두 에디션을 모두 설명하며, Pro가 필요한 페이지와 섹션에는 PRO 표시가 있습니다. Pro 고유 도구의 문제는 여기에서, 그 밖의 문제는 [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues)에서 보고해 주세요.
