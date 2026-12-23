{
 "controller": {
  "default": {
   "head_info_part_id": "head",
   "max_block_processing_speed": 0,
   "max_normal_speed": 0,
   "parts": {
    "X": {
     "coordinate": 0,
     "max_normal_speed": 1500,
     "max_rapid_speed": 1500,
     "preference": "negative",
     "reset": "never",
     "reversed": false,
     "tcp": false,
     "zero_position_offset": 0
    },
    "Y": {
     "coordinate": 1,
     "max_normal_speed": 1000,
     "max_rapid_speed": 1000,
     "preference": "negative",
     "reset": "never",
     "reversed": false,
     "tcp": false,
     "zero_position_offset": 0
    },
    "Z": {
     "coordinate": 2,
     "max_normal_speed": 600,
     "max_rapid_speed": 600,
     "preference": "negative",
     "reset": "never",
     "reversed": false,
     "tcp": false,
     "zero_position_offset": 0
    }
   },
   "table_part_id": "table"
  }
 },
 "fusion": {
  "default": {
   "guid": "a7a9b9bc-7c18-4334-ab45-067def4292d5"
  }
 },
 "general": {
  "capabilities": [
   "milling"
  ],
  "description": "3018 with MKS DLC32 (Grbl) and 500W ER11 spindle.\nTravel X 268, Y 310, Z 42 mm. Homes to the MAX end of each axis.\nPark position must be stored once with G28.1 before running a job.",
  "minimumRevision": 45805,
  "model": "3018 DLC32",
  "vendor": "Custom"
 },
 "kinematics": {
  "default": {
   "conventions": {
    "rotation": "right-handed"
   },
   "parts": [
    {
     "control": "driven",
     "direction": [
      1,
      0,
      0
     ],
     "home": -2,
     "id": "X",
     "max": 0,
     "min": -268,
     "name": "X",
     "parts": [
      {
       "control": "driven",
       "direction": [
        0,
        0,
        1
       ],
       "home": -2,
       "id": "Z",
       "max": 0,
       "min": -42,
       "name": "Z",
       "parts": [
        {
         "attach_frame": {
          "point": [
           0,
           0,
           0
          ],
          "x_direction": [
           1,
           0,
           0
          ],
          "z_direction": [
           0,
           0,
           1
          ]
         },
         "display_name": "Spindle",
         "id": "head",
         "spindle": {
          "max_speed": 12000,
          "min_speed": 0
         },
         "tool_station": {
          "coolants": null,
          "max_tool_diameter": 0,
          "max_tool_length": 0
         },
         "type": "head"
        }
       ],
       "type": "linear"
      }
     ],
     "type": "linear"
    },
    {
     "control": "driven",
     "direction": [
      0,
      -1,
      0
     ],
     "home": -2,
     "id": "Y",
     "max": 0,
     "min": -310,
     "name": "Y",
     "parts": [
      {
       "attach_frame": {
        "point": [
         -134,
         -155,
         0
        ],
        "x_direction": [
         1,
         0,
         0
        ],
        "z_direction": [
         0,
         0,
         1
        ]
       },
       "display_name": "Table",
       "id": "table",
       "type": "table"
      }
     ],
     "type": "linear"
    }
   ],
   "units": {
    "angle": "degrees",
    "length": "mm"
   }
  }
 },
 "machining": {
  "default": {
   "feedrate_ratio": 1,
   "tool_change_time": 120
  }
 },
 "post": {
  "default": {
   "path": "system://grbl.cps",
   "properties": {
    "safePositionMethod": "G28",
    "splitFile": "tool",
    "useM06": false
   }
  }
 },
 "tooling": {
  "default": {
   "has_tool_changer": false,
   "number_of_tools": 100,
   "supports_tool_preload": false
  }
 }
}