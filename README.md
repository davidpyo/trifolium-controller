

<p align="center">
  <img src="trifolium/logo/trifolium.svg" alt="Trifolium logo" width="200">
</p>

# trifolium-controller
 
 Open source brushless firmware for foam dart blasters, designed for the `trifolium` controller or a generic `RP2040` target with FET drive.

> [!WARNING]
> **Use this project at your own risk.** It drives motors, solenoids and batteries, and a wrong setting or wiring can damage hardware or injure someone. The author and contributors are not responsible for misconfiguration, or for any damage or injury caused by using the code or guidance in this project. It comes with no warranty, as set out in the [license](LICENSE).

## Getting started

 There is nothing to compile or install. Open the [web console](https://davidpyo.github.io/trifolium-controller/) and follow [Building and Flashing](trifolium/wiki/Building-and-Flashing.md) to flash your board, tell it which one you have, and set it up.

## Supported boards

 One firmware fits every board. These have presets:

 - **Trifolium:** v1.0, v1.1, v1.2, v1.3 and v1.4
 - **Diana:** v1.0, v1.1 and v1.2
 - **Bare modules:** Seeed XIAO RP2040 and Waveshare RP2040-Zero, with pins set by you or by a blaster config

 Another RP2040 board can be wired by hand in the web console.

## Features

 Closed loop PID, voltage monitoring, nonblocking screen, rpm drop based dart counting, voltage based solenoid timing adjustment etc.

## Web configurator: 

 https://davidpyo.github.io/trifolium-controller/

 It flashes released firmware too - pick a version from the list in **Flash Firmware**.

 To use it offline, download [trifolium-console.html](https://davidpyo.github.io/trifolium-controller/trifolium-console.html) (right-click, Save link as) and open it by double-clicking. It is the same page as the site's, in one file, with nothing to install.

## Releases

 See https://github.com/davidpyo/trifolium-controller/releases for the firmware releases. New versions go out as release candidates first, which the [prerelease console](https://davidpyo.github.io/trifolium-controller/prerelease/) flashes. See [RELEASING.md](RELEASING.md) for how a release is made.

## Bugs and feature requests

 Found a bug, or want the firmware or web console to do something it doesn't? Please open a [GitHub issue](https://github.com/davidpyo/trifolium-controller/issues). Check the open issues first, in case someone has already raised it, and add to that one instead.

 For a bug, include:
 - the version from the blaster's **About** screen, such as `v2.4.0-rc.1`
 - your board, and blaster if it is a published design
 - what you did, what you expected and what happened
 - a **Full Backup** saved from the web console, if the problem depends on your settings

## See the wiki for more details about settings and development!

 To work on the firmware, web console or tests, start with [Development](trifolium/wiki/Development.md).

 https://github.com/davidpyo/trifolium-controller/wiki

 The pages live in [`trifolium/wiki/`](trifolium/wiki) and are published to the wiki with each release, so edit them there, alongside the code they describe. An edit made in the Wiki tab is overwritten by the next publish.

## Credits

 This firmware is based on [Rune-Firmware](https://github.com/lucian3434/Rune-Firmware) and the [Dettlaff](https://github.com/ahalekelly/Dettlaff) codebase, with passthrough from the [Stinger](https://github.com/Project-Stinger/Firmware) codebase.

 Logo artwork by @hotkoin.

## License

 [GPL-3.0](LICENSE)
