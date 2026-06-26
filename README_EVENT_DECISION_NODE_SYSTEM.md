# StateForge Event, Decision, Action, and Trigger Node System

This guide documents how the StateForge event and decision chain editor works, what every node writes, and how the wires become Hearts of Iron IV script. It is written for modders using the editor, but it also matches the current generator in `event_decision_editor.py`.

## What The Chain Editor Writes

The editor writes into the selected mod folder only. The Hearts of Iron IV game folder is scanned for source data and existing IDs, but StateForge does not write to the game install.

When a country chain is saved, StateForge can write these files:

```text
events/<tag>_events.txt
localisation/english/<tag>_events_l_english.yml
common/decisions/<tag>_decisions.txt
common/decisions/categories/<tag>_decisions.txt
common/national_focus/*.txt
```

The exact focus file depends on the Focus Hook node. If the hooked focus already lives in the mod folder, StateForge patches that mod file. If the focus only exists in vanilla/DLC, StateForge copies the needed focus file into the mod first, then patches the mod copy. This keeps the game folder read-only.

Before overwriting a mod file, StateForge makes a backup copy. It also refuses to save generated event or decision script when obvious placeholder values are still present, because placeholder tags and fake IDs are one of the fastest ways to make HOI4 fail during load.

## The Main Mental Model

A chain is a small graph of nodes. Nodes are boxes. Wires are outgoing links from one node to another. Each wire has an output name. The output name tells the generator where the target node belongs in HOI4 script.

The editor is easiest to use left-to-right:

```text
Focus Hook or Decision -> Event -> Event Option -> Trigger -> Action -> Action
```

That shape is not mandatory, but it is the cleanest shape for most mod content.

## Node Types

StateForge currently supports five node types:

```text
Event
Action
Trigger
Decision
Focus Hook
```

### Event Node

An Event node writes a `country_event = { ... }` block into `events/<tag>_events.txt`.

Important fields:

```text
Receiver country
Event name
Event description
Picture GFX
Timeout days
Option 1
Option 2
Option 3
```

The generated event is always `is_triggered_only = yes`. That means it will not fire randomly on its own. It fires only when another script effect calls it, such as a Focus Hook, a Decision complete effect, or a Country Event action.

The generated event also receives a generated event ID:

```text
<namespace>.<number>
```

The namespace comes from the chain document. StateForge adds `add_namespace = <namespace>` at the top of the event file.

Event option wires matter. If an Event node has three options, the wire outputs are:

```text
option_1
option_2
option_3
```

`option_1` writes inside the first event option. `option_2` writes inside the second option. `option_3` writes inside the third option.

If an option has no wire, StateForge writes a harmless comment instead of leaving broken script behind.

### Action Node

An Action node writes HOI4 effects. It does not appear in-game by itself. It only does something when another node points at it.

Action nodes can be stacked. If Action A connects to Action B with the default output `next`, StateForge writes Action A first and Action B immediately after it in the same effect block. This is how you make one event option do several things at once.

The current action types are:

```text
transfer_state
declare_war
white_peace
add_political_power
add_manpower
add_stability
add_war_support
add_ideas
remove_ideas
set_country_flag
clear_country_flag
country_event
news_event
create_wargoal
puppet
annex_country
create_faction
add_to_faction
leave_faction
set_ruling_party
add_popularity
add_state_claim
release_puppet
add_equipment_to_stockpile
add_tech_bonus
custom_effect_text
```

Most action nodes also have three optional raw effect fields:

```text
Extra effect 1
Extra effect 2
Extra effect 3
```

Those are appended after the normal generated effect. They are useful when the built-in action is close but not enough. The editor does not invent syntax for these fields; it writes the text you enter. Keep braces balanced.

### Trigger Node

A Trigger node writes a condition block. Trigger nodes do not do anything alone. They gate another effect.

If an Event option points to a Trigger node, the generated option writes:

```hoi4
if = {
    limit = {
        <trigger content>
    }
    <effects from nodes connected after the trigger>
}
```

If the trigger fails, the actions after it do not run.

Current trigger types:

```text
controls_state
owns_state
at_war
has_war
has_country_flag
has_government
has_idea
has_tech
has_political_power
has_stability
has_war_support
is_faction_leader
is_in_faction_with
has_capitulated
num_divisions
strength_ratio
custom_trigger_text
```

Notes:

`controls_state` checks state control through `is_controlled_by`.

`owns_state` checks state ownership through `is_owned_by`.

`has_political_power` currently writes a daily political power check because HOI4 does not have a simple accumulated political power trigger in this position. Use `custom_trigger_text` if you need a variable-based stored-PP check.

`num_divisions` writes `num_of_troops`, which is a valid HOI4 trigger but is not an exact division-count trigger. Use `custom_trigger_text` for an exact scripted trigger.

Province-level checks are not a separate button yet. Use `custom_trigger_text` when you need a specific province condition instead of whole-state control.

### Decision Node

A Decision node writes into `common/decisions/<tag>_decisions.txt`.

StateForge also writes a matching category file:

```text
common/decisions/categories/<tag>_decisions.txt
```

HOI4 needs that category file or the decision tab may not appear even when the decision script itself loads.

Decision output wires:

```text
visible
available
complete
cancel
```

`visible` should connect to a Trigger node. It controls whether the decision appears at all. If no visible trigger is connected, StateForge writes `always = yes`.

`available` should connect to a Trigger node. It controls whether the visible decision can be clicked. If no available trigger is connected, StateForge writes `always = yes`.

`complete` connects to Action, Event, or Trigger nodes. These effects fire when the player takes the decision.

`cancel` connects to Action, Event, or Trigger nodes. These effects are written into `cancel_effect`.

Decisions currently use:

```hoi4
ai_will_do = {
    factor = 0
}
```

That keeps AI countries from taking generated decisions unless you manually edit the generated file later.

### Focus Hook Node

A Focus Hook node patches a focus completion reward so the focus fires a generated event.

The normal flow is:

```text
Focus Hook -> Event
```

When saved, StateForge finds the selected focus ID, copies the focus file into the mod if needed, and inserts a `country_event = { id = ... days = 1 }` call inside `completion_reward`.

Use one Focus Hook node for the focus that should start the chain. If several focuses should start different chains, use separate Focus Hook nodes and separate events.

## Wire Rules

Every node can have outgoing links. The source node decides what the output name means.

Event outputs:

```text
option_1
option_2
option_3
```

Action outputs:

```text
next
complete
success
```

The editor normally uses `next`. `complete` and `success` are also accepted by the generator for chained effects.

Trigger outputs:

```text
next
```

Any outgoing target after a Trigger runs inside the trigger's `if = { limit = { ... } }` block.

Decision outputs:

```text
visible
available
complete
cancel
```

Focus Hook outputs:

```text
next
```

In practice, connect a Focus Hook to an Event node.

StateForge now guards against accidental infinite loops. If a chain points back to a node already being written, the generator inserts a comment and stops following that loop.

## Common Patterns

### Focus Fires An Event

Build:

```text
Focus Hook -> Event
```

Result:

The selected focus receives a completion reward that fires the event. The event appears for the receiver country set on the Event node.

### Event Option Gives Political Power

Build:

```text
Event option_1 -> Action(add_political_power)
```

Result:

The first event option adds political power to the target country.

### Event Option Checks A Condition First

Build:

```text
Event option_1 -> Trigger(controls_state) -> Action(transfer_state)
```

Result:

The event option checks the trigger. The transfer runs only if the country controls the selected state.

### Stack Several Effects In One Option

Build:

```text
Event option_1 -> Action(white_peace) -> Action(transfer_state) -> Action(country_event)
```

Result:

The option writes white peace, then transfers states, then fires the next event.

### Decision With A Locked Requirement

Build:

```text
Decision available -> Trigger(has_country_flag)
Decision complete  -> Action(add_political_power)
```

Result:

The decision is visible, but it can only be clicked when the country has the flag. Clicking it gives political power.

### Decision Hidden Until A Date Or Custom Condition

The editor does not have a dedicated date trigger button in this build. Use a Trigger node with `custom_trigger_text`, then connect:

```text
Decision visible -> Trigger(custom_trigger_text)
```

Example custom trigger text:

```hoi4
date > 1938.1.1
```

## Worked Example: War, Maryland/Washington Control, White Peace, Land Transfer, Victory Event

Goal:

CAU goes to war. If CAU controls the required Maryland/Washington area, a scripted peace fires, land transfers, and a victory event appears.

Recommended node layout:

```text
Focus Hook
    -> Event: Border War Begins
        option_1 -> Action: Declare War
            next -> Event: War Started

Decision: Secure Maryland/Washington
    visible   -> Trigger: CAU At War
    available -> Trigger: CAU Controls Maryland/Washington
    complete  -> Action: White Peace
        next  -> Action: Transfer States
        next  -> Event: Victory Event
```

Step by step:

1. Create the starting Event.

   Make an Event node named `Border War Begins`.

   Set receiver country to CAU.

   Set option 1 to something like `Begin the campaign`.

2. Create the Declare War action.

   Add an Action node.

   Set Action type to `declare_war`.

   Set attacker to CAU.

   Set defender to the target country.

   Set war goal type to the desired war goal, usually `annex_everything` for a simple generated chain.

   Connect:

   ```text
   Border War Begins option_1 -> Declare War
   ```

3. Create the decision.

   Add a Decision node.

   Give it a real decision ID such as:

   ```text
   cau_secure_maryland_washington
   ```

   Give it a readable name and description.

4. Create the war visibility trigger.

   Add a Trigger node.

   Set Trigger type to `at_war`.

   Set Country A to CAU.

   Set Country B to the target country.

   Connect:

   ```text
   Secure Maryland/Washington visible -> CAU At War
   ```

5. Create the control trigger.

   If the area is represented by one HOI4 state, add one Trigger node using `controls_state`.

   If the area is represented by multiple HOI4 states, use a Trigger node with `custom_trigger_text` so you can require all of them in one condition.

   Example shape:

   ```hoi4
   all_of = {
       361 = { is_controlled_by = CAU }
       362 = { is_controlled_by = CAU }
   }
   ```

   Replace the state IDs with the actual state IDs shown by the map editor. Do not guess IDs from the state name.

   Connect:

   ```text
   Secure Maryland/Washington available -> CAU Controls Maryland/Washington
   ```

6. Create the white peace action.

   Add an Action node.

   Set Action type to `white_peace`.

   Set Country A to CAU.

   Set Country B to the target country.

7. Create the transfer action.

   Add an Action node.

   Set Action type to `transfer_state`.

   Use Pick States to select the exact states to transfer.

   Set Transfer to to CAU.

8. Create the victory event.

   Add an Event node named `Victory Event`.

   Set receiver country to CAU.

   Write the title, description, picture, and option text.

9. Wire the completion chain.

   Connect:

   ```text
   Secure Maryland/Washington complete -> White Peace
   White Peace next -> Transfer States
   Transfer States next -> Victory Event
   ```

10. Save and inspect the code.

   Press `VIEW CODE` first. Check that the decision has:

   ```text
   visible = { ... }
   available = { ... }
   complete_effect = { ... }
   ```

   Then press `WRITE / SAVE`.

## Event Pictures

Event pictures are referenced by GFX sprite name, not directly by image path.

If you use `IMPORT EVENT PHOTO`, StateForge converts the image to the event picture size and writes the matching interface sprite into the mod. The Event node then stores the generated `GFX_...` sprite name.

Rules:

```text
Use real image files: png, jpg, jpeg, tga, or bmp.
Avoid huge source images when possible.
Do not type random GFX names unless the game or mod actually defines them.
If an event window preview cannot load, check the HOI4 game folder and the sprite path.
```

## Validation And Safety

StateForge validates generated event, decision, and focus text before writing when a validator exists for that file type.

The generator checks for:

```text
Unbalanced braces
Known invalid HOI4 effects
Common placeholder values
Missing decision category files
Duplicate old StateForge-generated file names that could double-load
```

The editor cannot prove every custom raw script block is correct. Raw custom fields are for modders who know the HOI4 syntax they are entering.

## Practical Rules

Use country tags in uppercase.

Use unique event namespaces per country chain.

Use unique decision IDs.

Do not connect a node back into itself unless you are intentionally making a loop. StateForge will skip repeated nodes during generation, but the chain will be harder to understand.

Use Trigger nodes for conditions, not Action nodes.

Use Action nodes for effects, not Trigger nodes.

Use `custom_trigger_text` or `custom_effect_text` only when the built-in dropdown cannot express what you need.

Always use `VIEW CODE` before testing in HOI4.

Always keep a mod snapshot before writing a big chain.
