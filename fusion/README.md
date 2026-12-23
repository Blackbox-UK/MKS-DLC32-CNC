# Fusion machine profile

`3018-dlc32.mch` is a machine definition for Autodesk Fusion's Manufacture workspace. It has not
been imported into Fusion yet, so check these values there after importing it.

| Value | Set to | From |
|---|---|---|
| Travel X / Y / Z | 268 / 310 / 42 mm, machine coordinates 0 down to minus travel | `$130` `$131` `$132`, `$23=0` |
| Maximum speed X / Y / Z | 1500 / 1000 / 600 mm/min | `$110` `$111` `$112` |
| Spindle maximum | 12000 rpm | `$30` should match |
| Coolant, tool changer | none | the flood output pin is now the E-stop |
| Post processor | Fusion library "Grbl" | |
| Safe Retracts | G28 | see below |
| Split file | by tool | the post writes no pause for a tool change |

There is no 3D model of the machine, so it can't be used for collision checks.

## Store the park position once

The Grbl post moves Z with `G28 G91 Z0` at the start and end of every program, whatever the Safe Retracts
setting is, except "Clearance Height". It finishes with `G28 G91 X0 Y0`. `G28` goes to a position stored in the
controller, which is machine 0,0,0 until it is set. On this machine that is the point where the limit switches
trip, so it is likely to raise a hard limit alarm (`$21=1`).

After homing, send these, for example from the Pi's Code tab:

```
G53 G0 X-2 Y-2 Z-2
G28.1
```

`$#` should then show `[G28:-2.000,-2.000,-2.000]`. The controller keeps this when it is switched off.
Restoring the controller's defaults clears it.

## Import

1. Manufacture workspace > Manage > Machine Library.
2. Select a folder under My Machines (Local or Cloud), then Import, and choose `3018-dlc32.mch`.
3. In a Setup, under Machine, press Select and choose "3018 DLC32".

With Split file set to "by tool", posting makes one `.nc` file per tool, plus a short index file with
only comments in it. Run the files ending in the tool number, such as `job_1_T1.nc`.
