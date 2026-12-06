# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | **Polski** | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro to [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) bez ograniczeń Katalogu społeczności Home Assistant. To ta sama integracja, zbudowana z tego samego kodu, z tymi samymi kluczami dostępu, uprawnieniami, regułami MESA i zatwierdzeniami. Pro dodaje narzędzia, na które Katalog społeczności nie pozwala, na przykład edycję YAML i plików.

Każde narzędzie Pro jest chronione własną możliwością. Ma ona ustawienie Odmów, dopóki go nie zmienisz, z wyjątkiem klucza, którego persona ją obejmuje: tam zaczyna od Potwierdź.

## Co dodaje Pro

- Zmieniaj configuration.yaml i dołączane przez niego pliki YAML, w całości lub po jednym kluczu, oraz twórz i zastępuj pliki tekstowe dla niestandardowych kart, motywów i szablonów. Każdą zmianę można przywrócić w oknie Zmiany.
- Zmieniaj pliki urządzeń ESPHome za pomocą Device Builder: edytuj, twórz, przywracaj, archiwizuj je i zmieniaj ich nazwy, dodawaj komponenty i automatyzacje oraz zapisuj wartości w pliku secrets.yaml ESPHome. Wartość sekretu wpisujesz Ty podczas zatwierdzania, nigdy agent.
- Zmieniaj automatyzacje, skrypty i sceny w plikach dołączanych przez configuration.yaml.
- Zmieniaj lokalizację domu, strefę czasową, kraj, walutę, język i system jednostek. Każda zmiana czeka na Twoje zatwierdzenie.
- Więcej napraw w Przeglądzie stanu dla ustaleń wymagających edycji YAML, na przykład wykluczenie z rejestratora encji zapisującej zbyt dużo danych, usunięcie zaufanych sieci lub przeniesienie hasła do secrets.yaml.
- Utrzymuj działanie odpowiedzi Agent Chat, gdy jej strona jest ukryta.
- Przechwytuj dzienniki debugowania wszystkich integracji dla kluczy dostępu, którym pozwolisz je czytać.

## Instalacja

Pro zastępuje wydanie z Katalogu społeczności; obu nie można zainstalować jednocześnie. Twoje klucze dostępu, ustawienia i historia zostają zachowane, ponieważ Home Assistant przechowuje je oddzielnie od plików integracji.

1. W Katalogu społeczności otwórz Phoenix MCP i odinstaluj go. Nie usuwaj integracji Phoenix MCP w Ustawienia > Urządzenia i usługi.
2. W Katalogu społeczności otwórz **Dodaj z linku**, wpisz `https://github.com/leecaochang/Phoenix-MCP-Pro` w polu **Link do GitHub** i wybierz **Utwórz**. Jeśli Katalog społeczności zapyta o typ, wybierz **Integracja**. Dodanie wymaga połączenia z GitHubem, o które Home Assistant prosi po wybraniu **Utwórz**.
3. Zainstaluj Phoenix MCP Pro, a następnie uruchom ponownie Home Assistant.

Ustawienia > Ogólne > Informacje w panelu Phoenix pokazuje, które wydanie działa. Jeśli zainstalujesz Pro bez wcześniejszego odinstalowania Phoenix MCP, Pro zgłosi naprawę w Home Assistant: Katalog społeczności nadal wyświetla wydanie z Katalogu społeczności, więc jego następna aktualizacja zastąpiłaby Pro.

Aby wrócić, odinstaluj Phoenix MCP Pro w Katalogu społeczności i ponownie zainstaluj Phoenix MCP. Nadane możliwości Pro zostaną cofnięte. Po powrocie do Pro klucze, które nadal używają persony obejmującej te możliwości, odzyskują je z ustawieniem Potwierdź, a pozostałe mają ustawienie Odmów.

## Wersje

Pro jest wydawany razem z Phoenix MCP i ma ten sam numer wersji. Poprawka potrzebna tylko w Pro dodaje czwartą liczbę, na przykład 2.4.0.1.

## Dokumentacja i problemy

Przewodnik w panelu opisuje oba wydania; strony i sekcje wymagające Pro są oznaczone PRO. Problemy z własnymi narzędziami Pro zgłaszaj tutaj, a wszystkie pozostałe w [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
