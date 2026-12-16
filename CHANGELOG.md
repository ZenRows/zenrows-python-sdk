# Changelog

## [1.14.0](https://github.com/ZenRows/zenrows-python-sdk/compare/v1.13.0...v1.14.0) (2026-12-16)


### Features

* **client:** read the credits billed for a call from the response body ([3adf566](https://github.com/ZenRows/zenrows-python-sdk/commit/3adf5664f53154bef06df355fa508201c555122b))

## [1.13.0](https://github.com/ZenRows/zenrows-python-sdk/compare/v1.12.0...v1.13.0) (2026-11-06)


### Behaviour Changes

* **client:** with retries set, a POST, a PUT, a read timeout, a dropped connection and a target-site status are no longer retried, waits are jittered within a 90 s budget, and a non-int retries value warns ([5024f73](https://github.com/ZenRows/zenrows-python-sdk/commit/5024f7333f513961d987d93b1a4799ebb105eaf7))


### Features

* **client:** follow the shared retry policy when retries are turned on; still off by default ([5024f73](https://github.com/ZenRows/zenrows-python-sdk/commit/5024f7333f513961d987d93b1a4799ebb105eaf7))

## [1.12.0](https://github.com/ZenRows/zenrows-python-sdk/compare/v1.11.0...v1.12.0) (2026-10-30)


### Features

* **crawl:** get notified by webhook when a crawl starts, completes, stops or fails ([#72](https://github.com/ZenRows/zenrows-python-sdk/issues/72)) ([42a6e37](https://github.com/ZenRows/zenrows-python-sdk/commit/42a6e378a49590ae57d8f29e10a6d86d7a693640))

## [1.11.0](https://github.com/ZenRows/zenrows-python-sdk/compare/v1.10.0...v1.11.0) (2026-10-20)


### Features

* **extract:** remove the autoparse fallback and add domain preparation ([#54](https://github.com/ZenRows/zenrows-python-sdk/issues/54)) ([bd47d9e](https://github.com/ZenRows/zenrows-python-sdk/commit/bd47d9e80c2b58c759c08c7eaf5fd85c6db54701))

## [1.10.0](https://github.com/ZenRows/zenrows-python-sdk/compare/v1.9.1...v1.10.0) (2026-10-20)


### Features

* **batch:** verify webhook signatures, skip expired results and match the API's responses ([#65](https://github.com/ZenRows/zenrows-python-sdk/issues/65)) ([d954742](https://github.com/ZenRows/zenrows-python-sdk/commit/d954742db5b0944b739dae87954ee1cc0098d433))

## [1.9.1](https://github.com/ZenRows/zenrows-python-sdk/compare/v1.9.0...v1.9.1) (2026-10-19)


### Bug Fixes

* **crawl:** send zenrows/&lt;version&gt; python from the Crawl client ([#63](https://github.com/ZenRows/zenrows-python-sdk/issues/63)) ([b397bb6](https://github.com/ZenRows/zenrows-python-sdk/commit/b397bb6765bf348ac1b20535d0058aded52ef2e8))

## [1.9.0](https://github.com/ZenRows/zenrows-python-sdk/compare/v1.8.0...v1.9.0) (2026-10-16)


### Features

* **crawl:** read the discovery strategies a crawl ran with, and save a page as a file ([#49](https://github.com/ZenRows/zenrows-python-sdk/issues/49)) ([8f1aa10](https://github.com/ZenRows/zenrows-python-sdk/commit/8f1aa10136830ba248c8727337b961bda554bfd7))

## [1.8.0](https://github.com/ZenRows/zenrows-python-sdk/compare/v1.7.0...v1.8.0) (2026-10-14)


### Features

* **crawl:** accept markdown as an output format ([#44](https://github.com/ZenRows/zenrows-python-sdk/issues/44)) ([1592826](https://github.com/ZenRows/zenrows-python-sdk/commit/1592826e3d9d78332d6148c793aca51413087770))

## Older releases

Releases before 1.8.0 are listed on [GitHub Releases](https://github.com/ZenRows/zenrows-python-sdk/releases).
