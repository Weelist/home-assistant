# Weelist for Home Assistant

Your [Weelist](https://weelist.app) shared lists in Home Assistant: shopping, chores, trips, anything.

- Every Weelist list becomes a to-do list. New lists show up by themselves.
- Add, tick off, rename, reorder and delete, from any dashboard, automation or voice assistant.
- What you change in Home Assistant is in everybody's Weelist app at once. What others change in the
  app shows up in seconds while you have the list open, and in a few minutes for your automations.
- Quantities come along: "Milk", "2 L".
- What you delete goes to the Weelist bin, where you can recover it for 30 days.

## Install

1. Open this repository in the Marketplace of your Home Assistant, install it and restart Home Assistant:

   [![Open this repository in the Marketplace of your Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Weelist&repository=home-assistant&category=integration)

2. Add Weelist:

   [![Add Weelist to your Home Assistant.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=weelist)

3. Weelist opens in your browser. Sign in as always and press **Allow**. Home Assistant never sees your password.

Needs Home Assistant 2026.11 or later.

## Ideas

Add what is missing with your voice: *"Add milk to Shopping"*.

Put something on the list when a machine asks for it:

```yaml
automation:
  - alias: Dishwasher salt
    triggers:
      - trigger: state
        entity_id: binary_sensor.dishwasher_salt_low
        to: "on"
    actions:
      - action: todo.add_item
        target:
          entity_id: todo.shopping
        data:
          item: Dishwasher salt
```

Remind you when you get to the supermarket:

```yaml
automation:
  - alias: Shopping at the supermarket
    triggers:
      - trigger: zone
        entity_id: person.ana
        zone: zone.supermarket
        event: enter
    conditions:
      - condition: numeric_state
        entity_id: todo.shopping
        above: 0
    actions:
      - action: notify.mobile_app_ana
        data:
          message: "{{ states('todo.shopping') }} things left on the list"
```

## What it can and cannot do

Home Assistant gets a connection of its own, with your permission. It can read your lists and those shared with you,
and add, change, tick off or delete what is on them. It cannot delete lists, invite people, or see or change your
account.

To disconnect it, open Weelist and go to **My profile > Privacy and security**. It stops working at once.

Weelist has no due dates, so Home Assistant does not offer them on these lists.

## Languages

Its messages come in 57 languages, the ones Home Assistant and Weelist share, and follow the language of your Home
Assistant. Voice depends on what its assistant understands in yours: in some languages it can add and tick off, in
others only add, and in the rest not yet.

## Something does not work?

[Open an issue](https://github.com/Weelist/home-assistant/issues) and attach the diagnostics: **Settings > Devices &
services > Weelist > ⋮ > Download diagnostics**. They have no names, texts or accounts, only how many things there are.

This integration is made by the people behind Weelist. It is not made or endorsed by Home Assistant.
