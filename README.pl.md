# Phoenix MCP Pro

[English](README.md) | [Español](README.es.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Deutsch](README.de.md) | [Nederlands](README.nl.md) | **Polski** | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-Hant.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Русский](README.ru.md) | [Svenska](README.sv.md) | [Dansk](README.da.md) | [Norsk Bokmål](README.nb.md) | [Suomi](README.fi.md)

Phoenix MCP Pro to [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP) bez ograniczeń Marketplace w Home Assistant. To ta sama integracja, zbudowana z tego samego kodu, z tymi samymi kluczami dostępu, uprawnieniami, barierami ochronnymi i zatwierdzeniami.

## Co dodaje Pro

- Zmieniaj configuration.yaml i dołączane przez niego pliki YAML, w całości lub po jednym kluczu, oraz twórz i zastępuj pliki tekstowe dla niestandardowych kart, motywów i szablonów. Większość zmian można przywrócić w oknie Zmiany.
- Zmieniaj pliki urządzeń ESPHome za pomocą Device Builder: edytuj, twórz, przywracaj, archiwizuj je i zmieniaj ich nazwy, dodawaj komponenty i automatyzacje oraz zapisuj wartości w pliku secrets.yaml ESPHome. Wartość sekretu wpisujesz Ty podczas zatwierdzania, nigdy agent.
- Zmieniaj automatyzacje, skrypty i sceny w plikach dołączanych przez configuration.yaml.
- Zmieniaj lokalizację domu, strefę czasową, kraj, walutę, język i system jednostek. Każda zmiana czeka na Twoje zatwierdzenie.
- Więcej napraw w Przeglądzie stanu dla wyników wymagających edycji YAML, na przykład wykluczenie z rejestratora encji zapisującej zbyt dużo danych, usunięcie zaufanych sieci lub przeniesienie hasła do secrets.yaml.
- Instaluj ponownie integrację z Marketplace w zainstalowanej wersji, aby naprawić brakujące lub uszkodzone pliki. Każda ponowna instalacja czeka na Twoje zatwierdzenie.
- Utrzymuj działanie odpowiedzi Agent Chat, gdy jej strona jest ukryta.
- Przechwytuj logi debugowania wszystkich integracji dla kluczy dostępu, którym pozwolisz je czytać.

## Instalacja

Pro zastępuje wydanie z Marketplace; obu nie można zainstalować jednocześnie. Marketplace odinstaluje Phoenix MCP dopiero po usunięciu jego integracji. Usunięcie integracji unieważnia klucze dostępu i usuwa konta dostawców AI. Czyści też ustawienia przeglądu stanu, agenta głosowego, Asystenta, zadań AI i dostawcy decyzji. Bariery ochronne, pozostałe ustawienia, dzienniki i historia zmian zostają zachowane, a Pro z nich korzysta.

Jeśli nie masz zainstalowanego wydania z Marketplace, przejdź do kroku 3.

1. W Ustawienia > Urządzenia oraz usługi usuń integrację Phoenix MCP.
2. W Marketplace otwórz Phoenix MCP i odinstaluj go.
3. W Marketplace otwórz **Dodaj z linku**, wpisz `https://github.com/leecaochang/Phoenix-MCP-Pro` w polu **Link do GitHub** i wybierz **Utwórz**.
4. Zainstaluj Phoenix MCP Pro, a następnie uruchom ponownie Home Assistant.
5. W Ustawienia > Urządzenia oraz usługi dodaj Phoenix MCP. Następnie ponownie dodaj konta dostawców AI i utwórz nowy klucz dostępu dla każdej aplikacji.

Ustawienia > Ogólne > Informacje w panelu Phoenix pokazuje, które wydanie działa.

Aby wrócić, usuń integrację, odinstaluj Phoenix MCP Pro w Marketplace i zainstaluj Phoenix MCP. Następnie uruchom ponownie Home Assistant, dodaj integrację i ponownie skonfiguruj konta i klucze.

## Wersje

Pro jest wydawany razem z Phoenix MCP i ma ten sam numer wersji. Poprawka potrzebna tylko w Pro dodaje czwartą liczbę, na przykład 3.0.0.1.

## Dokumentacja i problemy

Przewodnik w panelu opisuje oba wydania; sekcje wymagające Pro są oznaczone PRO. Problemy z własnymi narzędziami Pro zgłaszaj tutaj, a wszystkie pozostałe w [Phoenix MCP](https://github.com/leecaochang/Phoenix-MCP/issues).
