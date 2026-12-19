# Platinum

[简体中文](README.md) | English

A **MCDReforged** plugin for **Satori-based group-chat bridging**. The protocol supports many platforms — **QQ official bots work!**

> ✅ **QQ official bots are supported.** You can connect a QQ official bot (platform `qq`, e.g. the llbot adapter) directly.
> Its group ID is a `group_openid` hash (e.g. `FDEE23093075EAC19160F1E8378E61CD`), **not** the QQ group number.
> QQ official group bots usually only receive messages when @mentioned; proactive sending may also be platform-limited.

## Features

- ✅ **QQ official bots supported** (platform `qq`)
- Satori protocol via the [Palladium](https://github.com/HzSKYMirror/Palladium) API for sending/receiving
- Game → Group: player chat, join, leave
- Group → Game: forward group messages into the server (optionally require a prefix)
- Filter words: messages containing any keyword are not forwarded (both directions, case-insensitive by default)
- Message format: configurable templates per direction / event
- Multiple groups: forward groups (game→group) and listen groups (group→game) are configured separately
- Listen groups may define a custom display `name`, so `[GroupName]` looks clean in game
- Only forward group messages into the game when players are online (requires `online_player_api`)
- Reconnect and automatic XML escaping are handled centrally by [Palladium](https://github.com/HzSKYMirror/Palladium)

## Credits

The Satori server used during development and testing is provided by
**[linyuchen/llbot](https://github.com/linyuchen/llbot)**.

## Requirements

Install these MCDR plugins (e.g. `!!MCDR plugin install <id>` from the MCDR console):

- [Palladium](https://github.com/HzSKYMirror/Palladium): provides the Satori connection and messaging API
- `online_player_api`: provides `get_player_list()`

> The `websocket-client` Python dependency is handled by [Palladium](https://github.com/HzSKYMirror/Palladium).

## Install / Update

**Prefer the MCDR command** (it pulls from the MCDR plugin catalogue and applies it):

```bash
# install
!!MCDR plugin install palladium
!!MCDR plugin install platinum
# update to the latest version
!!MCDR plugin install -U palladium
!!MCDR plugin install -U platinum
```

> Alternatively, download `Platinum-<version>.mcdr`, put it into MCDR's `plugins/` directory, then run `!!MCDR reload plugin`.

On first load a commented default `config/platinum/config.yml` is generated; to update to the latest version run `!!MCDR plugin install -U platinum` — your config is preserved.

## Default config

The first load generates a commented `config/platinum/config.yml`. Without comments, it is roughly:

```yaml
enabled: true
debug: false

forward_game_to_group: true
forward_group_to_game: true
forward_join: true
forward_leave: true

forward_groups:
#  - "123456789"
#  - FDEE23093075EAC19160F1E8378E61CD

listen_groups:
#  - FDEE23093075EAC19160F1E8378E61CD:
#      name: "Cloud Mirror"
#  - "987654321"

group_to_game_prefix: ""
only_when_players_online: true

filter_words:
  # The plugin writes a set of built-in default filter words on first generation;
  # edit this list as needed.

format:
  game_to_group: "<{player}> {message}"
  group_to_game: "[{group}] {sender}: {message}"
  join: "🟢 {player} joined Ionia"
  leave: "🔴 {player} defected to Noxus"
```

## Satori connection (provided by [Palladium](https://github.com/HzSKYMirror/Palladium))

This plugin no longer connects to Satori directly. All connection parameters live in the
[Palladium](https://github.com/HzSKYMirror/Palladium)'s `config/palladium/config.yml`: `host` / `port` / `token` / `platform` /
`self_id` / `secure` and reconnect settings. See the [Palladium](https://github.com/HzSKYMirror/Palladium) docs.

An empty `token` falls back to env var `PALLADIUM_SATORI_TOKEN`; if still empty, no connection is made.
Empty `platform` / `self_id` use the first login account returned by READY.

## Group settings

- `forward_groups`: **game → group** targets, multiple allowed
- `listen_groups`: **group → game** sources, multiple allowed

They are independent; the same group can appear in both.

> For **QQ official bots**, a group ID is a `group_openid` hash (e.g. `FDEE23093075EAC19160F1E8378E61CD`),
> **not** the QQ group number. To get it: add the bot to the group, @mention it with a message, set `debug: true`,
> and read `channel=...` from the log.

### Group name mapping (optional)

No separate `group_names` section is needed. Put `name` directly under the group ID in `listen_groups`;
omit it to auto-query the real group name from Satori and cache it:

```yaml
listen_groups:
  - FDEE23093075EAC19160F1E8378E61CD:
      name: "Cloud Mirror"
  - "987654321"          # just the group ID when no custom name is needed
```

Inline `- "ID": "Name"`, explicit `- {id: "ID", name: "Name"}` and bare IDs are also accepted.
The group ID must be followed by a colon (`FDEE...:`) and then an indented `name:`; if you write a bare
`- FDEE...` followed by `name:`, the plugin auto-fixes and rewrites the file.

## Group → game prefix and online gating

- `group_to_game_prefix`: only group messages starting with this prefix are forwarded into the game (prefix is stripped); **empty by default** (no prefix filtering)
- `only_when_players_online`: when `true`, group messages are not forwarded into the game if no players are online

## Filters and debug

- `filter_words`: messages containing any keyword are not forwarded (both directions). The first generated config contains a set of built-in default filter words; edit the list as needed.
- Filtering is **always case-insensitive**; there is no separate toggle
- `debug`: at the top of the config (right under `enabled`); when `true`, logs the channel/guild/sender of every received group message

## Message format

Customize under `format`. Placeholders:

| Placeholder | Meaning |
| --- | --- |
| `{player}` | Player name |
| `{message}` | Message |
| `{sender}` | Group nickname |
| `{group}` | Group ID or name |

Defaults:

```yaml
format:
  game_to_group: "<{player}> {message}"
  group_to_game: "[{group}] {sender}: {message}"
  join: "🟢 {player} joined Ionia"
  leave: "🔴 {player} defected to Noxus"
```

> Satori `message.content` is an XML fragment, so `<` `>` `&` would be parsed as tags. The plugin
> **auto-escapes** outgoing text before sending, so `game_to_group: "<{player}> {message}"` renders as
> `<PlayerName> message` in the group instead of being swallowed.

## Reloading config

After editing `config.yml`, run `!!MCDR reload plugin platinum` (this plugin registers no in-game commands).

## Notes

- Player chat is parsed from MCDR `GeneralInfo` (`info.is_player`); lines starting with `/` are not forwarded.
- `§` color codes are **always** stripped before forwarding (not configurable); invisible control chars in nicknames are cleaned too.
- Group messages are delivered in game via a server-wide broadcast (`say`).

## License

Licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).
