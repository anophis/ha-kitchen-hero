# Changelog

## v0.2.4

- Items from Alexa start with capital letters ("milch" becomes "Milch"); spoken amounts like "zwei Liter" are
  recognized by the server.

## v0.2.3

- Fix: instant updates via Home Assistant Cloud failed, so changes only showed up with the 15-minute poll.
- Fix: items taken over from Alexa show up on the Kitchen Hero list at once.
- Fix: the 5-minute Alexa catch-up crashed.

## v0.2.2

- Options: fields now say whether they are an Alexa list or a Kitchen Hero list.
- Alexa lists are offered by name (only lists of the Alexa Devices integration).
- Kitchen Hero lists are loaded fresh when the options open, so new lists show up at once.

## v0.2.1

- Options grouped into "Shopping list" and "Meal plan".

## v0.2.0

- Alexa bridge (optional): new items on a chosen Alexa list move to a Kitchen Hero list and are removed from Alexa.
- Meals from an Alexa list: items like "Lasagne für morgen Abend" are planned; without a day, the next dinner.
- Items are never added twice, even if removing them from Alexa fails and is retried.

## v0.1.0

- First version.
- Each shopping list as a to-do list (Assist: "add milk to <list>").
- Meal plan as a calendar (breakfast 8:00, lunch 12:00, dinner 18:00).
- Assist sentences to plan meals and ask what's planned; action `kitchen_hero.plan_meal`.
- Instant updates via Home Assistant Cloud, polling every 15 minutes as fallback.
- Integration icon.
