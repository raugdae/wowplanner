"""Détails des runs (combatdetails.py) sur de vraies lignes d'un journal de WoW Forever (1.60.1, journal avancé,
décembre 2026), recopiées telles quelles. Seuls changements : l'entrée dans une instance et le combat de boss autour
(le journal venait de l'extérieur) ; pour certains tests, Aleshka passée dans notre groupe (drapeaux 0x518 → 0x512)
et une mort de Hollie ajoutée (WOLF_GROUP, DEATH)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from wowplanner import combatlog
from wowplanner.combatdetails import advanced_end
from wowplanner import webreplay
from wowplanner.webreplay import assign_floors, dungeon_maps, floor_grids, map_outline

ALESHKA = "Player-6941-08D4D2E5"
HOLLIE = "Player-6939-00C59D62"

WOLF = """\
12/3/2026 17:01:28.9431  SWING_DAMAGE,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,156,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,12,15,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:28.9431  SWING_DAMAGE_LANDED,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Player-6941-08D4D2E5,0000000000000000,716,728,63,0,379,0,0,0,0,638,638,0,-5380.74,-668.50,1426,6.1280,2,12,15,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:29.5761  SWING_DAMAGE,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Pet-0-7093-0-12745-1860-010036E9AF,Player-6941-08D4D2E5,311,311,35,0,832,0,0,0,0,147,147,0,-5380.21,-665.55,1426,6.1445,2,5,6,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:29.5771  SWING_DAMAGE_LANDED,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,151,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,5,6,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:31.2761  SPELL_CAST_START,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,0000000000000000,nil,0x80000000,0x80000000,172,"Corruption",0x20
12/3/2026 17:01:31.3761  SWING_DAMAGE,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Pet-0-7093-0-12745-1860-010036E9AF,Player-6941-08D4D2E5,302,311,35,0,832,0,0,0,0,127,147,0,-5375.04,-667.95,1426,5.4556,2,5,6,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:31.3761  SWING_DAMAGE_LANDED,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,146,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,5,6,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:32.9771  SPELL_CAST_SUCCESS,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,172,"Corruption",0x20,Player-6941-08D4D2E5,0000000000000000,720,728,63,0,379,0,0,0,0,638,638,35,-5380.74,-668.50,1426,0.0233,2
12/3/2026 17:01:32.9771  SPELL_CAST_SUCCESS,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,980,"Plaie d'agonie",0x20,Player-6941-08D4D2E5,0000000000000000,720,728,63,0,379,0,0,0,0,603,638,25,-5380.74,-668.50,1426,0.0233,2
12/3/2026 17:01:32.9781  SPELL_AURA_APPLIED,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,172,"Corruption",0x20,DEBUFF
12/3/2026 17:01:32.9781  SPELL_AURA_APPLIED,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,980,"Plaie d'agonie",0x20,DEBUFF
12/3/2026 17:01:33.1091  SWING_DAMAGE,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Pet-0-7093-0-12745-1860-010036E9AF,Player-6941-08D4D2E5,293,311,35,0,832,0,0,0,0,134,147,0,-5375.04,-667.95,1426,5.4556,2,6,7,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:33.1101  SWING_DAMAGE_LANDED,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,140,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,6,7,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:34.4431  SPELL_CAST_START,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,0000000000000000,nil,0x80000000,0x80000000,707,"Immolation",0x4
12/3/2026 17:01:34.8761  SWING_MISSED,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,DODGE,nil
12/3/2026 17:01:35.0101  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,980,"Plaie d'agonie",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,137,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,3,3,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:35.9431  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,172,"Corruption",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,127,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,10,10,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:36.1781  SPELL_CAST_SUCCESS,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,707,"Immolation",0x4,Player-6941-08D4D2E5,0000000000000000,722,728,63,0,379,0,0,0,0,596,638,45,-5380.74,-668.50,1426,0.0272,2
12/3/2026 17:01:36.1781  SPELL_AURA_APPLIED,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,707,"Immolation",0x4,DEBUFF
12/3/2026 17:01:36.1781  SPELL_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,707,"Immolation",0x4,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,110,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,17,17,-1,4,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:36.1781  SPELL_CAST_START,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,0000000000000000,nil,0x80000000,0x80000000,695,"Trait de l'ombre",0x20
12/3/2026 17:01:36.6091  SWING_DAMAGE,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Pet-0-7093-0-12745-1860-010036E9AF,Player-6941-08D4D2E5,285,311,35,0,832,0,0,0,0,127,147,0,-5375.04,-667.95,1426,5.4556,2,6,8,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:36.6101  SWING_DAMAGE_LANDED,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,104,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,6,8,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:36.9431  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,980,"Plaie d'agonie",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,101,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,3,3,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:38.1761  SPELL_CAST_SUCCESS,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,695,"Trait de l'ombre",0x20,Player-6941-08D4D2E5,0000000000000000,724,728,63,0,379,0,0,0,0,555,638,40,-5380.74,-668.50,1426,0.0272,2
12/3/2026 17:01:38.1771  SPELL_CAST_START,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,0000000000000000,nil,0x80000000,0x80000000,695,"Trait de l'ombre",0x20
12/3/2026 17:01:38.2761  SWING_DAMAGE,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Pet-0-7093-0-12745-1860-010036E9AF,Player-6941-08D4D2E5,277,311,35,0,832,0,0,0,0,135,147,0,-5375.04,-667.95,1426,5.4556,2,5,6,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:38.2761  SPELL_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,695,"Trait de l'ombre",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,79,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,22,22,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:38.2761  SWING_DAMAGE_LANDED,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,74,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,5,6,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:39.0431  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,172,"Corruption",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,64,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,10,10,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:39.0431  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,980,"Plaie d'agonie",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,61,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,3,3,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:39.2431  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,707,"Immolation",0x4,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,55,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,6,6,-1,4,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:40.0431  SPELL_CAST_SUCCESS,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,695,"Trait de l'ombre",0x20,Player-6941-08D4D2E5,0000000000000000,726,728,63,0,379,0,0,0,0,531,638,40,-5380.74,-668.50,1426,0.0272,2
12/3/2026 17:01:40.0431  SWING_DAMAGE,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Pet-0-7093-0-12745-1860-010036E9AF,Player-6941-08D4D2E5,270,311,35,0,832,0,0,0,0,135,147,0,-5375.04,-667.95,1426,5.4556,2,5,7,-1,1,0,1,0,nil,nil,nil
12/3/2026 17:01:40.0431  SWING_DAMAGE_LANDED,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,50,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,5,7,-1,1,0,1,0,nil,nil,nil
12/3/2026 17:01:40.2101  SPELL_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,695,"Trait de l'ombre",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,29,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,21,21,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:40.4431  SPELL_CAST_SUCCESS,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,1120,"Siphon d'âme",0x20,Player-6941-08D4D2E5,0000000000000000,726,728,63,0,379,0,0,0,0,492,638,55,-5380.74,-668.50,1426,0.0272,2
12/3/2026 17:01:40.4431  SPELL_AURA_APPLIED,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,1120,"Siphon d'âme",0x20,DEBUFF
12/3/2026 17:01:40.9761  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,980,"Plaie d'agonie",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,26,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,3,3,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:41.8761  SWING_DAMAGE,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Pet-0-7093-0-12745-1860-010036E9AF,Player-6941-08D4D2E5,262,311,35,0,832,0,0,0,0,127,147,0,-5375.04,-667.95,1426,5.4556,2,6,7,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:41.8761  SWING_DAMAGE_LANDED,Pet-0-7093-0-12745-1860-010036E9AF,"Чардоко",0x1118,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,20,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,6,7,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:01:41.9761  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,172,"Corruption",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,10,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,10,10,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:42.2101  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,707,"Immolation",0x4,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,4,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,3.2983,8,6,6,-1,4,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:42.9431  SPELL_AURA_REMOVED,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,172,"Corruption",0x20,DEBUFF
12/3/2026 17:01:42.9431  SPELL_AURA_REMOVED,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,980,"Plaie d'agonie",0x20,DEBUFF
12/3/2026 17:01:42.9431  SPELL_AURA_REMOVED,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,707,"Immolation",0x4,DEBUFF
12/3/2026 17:01:42.9431  SPELL_PERIODIC_DAMAGE,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,980,"Plaie d'agonie",0x20,Creature-0-6848-0-43943-1131-000091915C,0000000000000000,0,156,30,0,322,0,0,0,1,0,0,0,-5377.12,-667.93,1426,0.0109,8,6,6,2,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:01:43.0431  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,0
12/3/2026 17:01:43.2761  SPELL_PERIODIC_ENERGIZE,Player-6941-06407568,"Bezimienny-Tarczownik-Normal-EU",0x528,0x80000000,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,19742,"Bénédiction de sagesse",0x2,Player-6941-08D4D2E5,0000000000000000,728,728,63,0,379,0,0,0,0,454,638,0,-5380.74,-668.50,1426,0.1567,2,12.0000,0.0000,0,638
12/3/2026 17:01:43.6101  SPELL_AURA_REMOVED,Player-6941-08D4D2E5,"Aleshka-Shevtsov-Normal-EU",0x518,0x80000000,Creature-0-6848-0-43943-1131-000091915C,"Loup blanc",0xa48,0x80000000,1120,"Siphon d'âme",0x20,DEBUFF
"""
# Pour les tests du familier : Aleshka (une inconnue, à côté) passée dans notre groupe.
WOLF_GROUP = WOLF.replace('"Aleshka-Shevtsov-Normal-EU",0x518', '"Aleshka-Shevtsov-Normal-EU",0x512')
# Mort ajoutée pour les tests (dans le vrai journal, Hollie survit).
DEATH = ('12/3/2026 17:02:41.0000  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,Player-6939-00C59D62,'
         '"Hollie-Tétine-Normal-EU",0x511,0x80000000,0\n')

BEAR = """\
12/3/2026 17:02:35.0000  ENCOUNTER_START,9001,"Ours Griffeglace",1,5,36
12/3/2026 17:02:36.0761  SPELL_CAST_SUCCESS,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,2767,"Mot de l'ombre : Douleur",0x20,Player-6939-00C59D62,0000000000000000,1837,1837,312,120,402,0,0,0,0,2140,2140,230,-5319.66,-691.63,1426,5.3613,32
12/3/2026 17:02:36.0761  SPELL_AURA_APPLIED,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,2767,"Mot de l'ombre : Douleur",0x20,DEBUFF
12/3/2026 17:02:36.0801  SPELL_AURA_APPLIED,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,15258,"Tissage de l'ombre",0x20,DEBUFF
12/3/2026 17:02:37.6101  SPELL_CAST_SUCCESS,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,19277,"Peste dévorante",0x20,Player-6939-00C59D62,0000000000000000,1837,1837,312,120,402,0,0,0,0,2027,2140,495,-5315.06,-697.70,1426,5.3613,32
12/3/2026 17:02:37.6111  SPELL_AURA_APPLIED,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,19277,"Peste dévorante",0x20,DEBUFF
12/3/2026 17:02:38.9261  SWING_DAMAGE,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,0000000000000000,164,164,26,0,85,0,0,0,1,0,0,0,-5312.11,-701.28,1426,2.0344,7,7,11,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:02:38.9261  SWING_DAMAGE_LANDED,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Player-6939-00C59D62,0000000000000000,1830,1837,312,120,402,0,0,0,0,1903,2140,0,-5314.97,-697.11,1426,5.3613,32,7,11,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:02:39.1351  SPELL_PERIODIC_DAMAGE,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,2767,"Mot de l'ombre : Douleur",0x20,Creature-0-6848-0-43943-1196-0000118B14,0000000000000000,73,164,26,0,85,0,0,0,1,0,0,0,-5312.73,-700.30,1426,2.5951,7,91,87,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:02:40.6401  SPELL_PERIODIC_DAMAGE,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,19277,"Peste dévorante",0x20,Creature-0-6848-0-43943-1196-0000118B14,0000000000000000,4,164,26,0,85,0,0,0,1,0,0,0,-5312.95,-700.16,1426,2.1546,7,69,66,-1,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:02:40.6401  SPELL_HEAL,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,19277,"Peste dévorante",0x20,Player-6939-00C59D62,0000000000000000,1837,1837,312,120,402,0,0,0,0,1906,2140,0,-5314.97,-697.11,1426,5.3613,32,69,69,62,0,nil
12/3/2026 17:02:40.8931  SWING_DAMAGE,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,0000000000000000,4,164,26,0,85,0,0,0,1,0,0,0,-5312.95,-700.16,1426,2.1546,7,7,11,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:02:40.8941  SWING_DAMAGE_LANDED,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Player-6939-00C59D62,0000000000000000,1830,1837,312,120,402,0,0,0,0,1906,2140,0,-5314.97,-697.11,1426,5.3613,32,7,11,-1,1,0,0,0,nil,nil,nil
12/3/2026 17:02:42.1311  SPELL_AURA_REMOVED,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,2767,"Mot de l'ombre : Douleur",0x20,DEBUFF
12/3/2026 17:02:42.1311  SPELL_AURA_REMOVED,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,15258,"Tissage de l'ombre",0x20,DEBUFF
12/3/2026 17:02:42.1311  SPELL_AURA_REMOVED,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,19277,"Peste dévorante",0x20,DEBUFF
12/3/2026 17:02:42.1311  PARTY_KILL,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,0
12/3/2026 17:02:42.1311  SPELL_PERIODIC_DAMAGE,Player-6939-00C59D62,"Hollie-Tétine-Normal-EU",0x511,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,2767,"Mot de l'ombre : Douleur",0x20,Creature-0-6848-0-43943-1196-0000118B14,0000000000000000,0,164,26,0,85,0,0,0,1,0,0,0,-5312.95,-700.16,1426,2.1546,7,91,87,87,32,0,0,0,nil,nil,nil,ST
12/3/2026 17:02:42.1311  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,Creature-0-6848-0-43943-1196-0000118B14,"Ours Griffeglace",0x10a48,0x80000000,0
12/3/2026 17:02:42.2000  ENCOUNTER_END,9001,"Ours Griffeglace",1,5,1,7200
"""

HEAD = """\
12/3/2026 16:58:29.4831  COMBAT_LOG_VERSION,22,ADVANCED_LOG_ENABLED,1,BUILD_VERSION,1.60.1,PROJECT_ID,18
12/3/2026 17:01:00.0000  ZONE_CHANGE,36,"Les Mortemines",1
"""
MTIME = datetime(2026, 12, 3, 17, 0, tzinfo=timezone.utc).timestamp()


def details(death: str = DEATH):
    beat, rest = BEAR.split("12/3/2026 17:02:42.1311", 1)
    lines = (HEAD + WOLF_GROUP + beat + death + "12/3/2026 17:02:42.1311" + rest).splitlines(keepends=True)
    result = combatlog.parse_lines(lines, combatlog.Clock(60, MTIME))
    assert result.unreadable == 0 and len(result.runs) == 1
    return result.runs[0].as_dict()["details"]


def test_feign_death_is_not_a_death():
    """UNIT_DIED terminé par 1 : inconscient (Feindre la mort du chasseur, vu sur Forever), pas une mort."""
    assert details(DEATH.replace(",0x80000000,0\n", ",0x80000000,1\n"))["deaths"] == []


def test_advanced_block_found_by_shape():
    """19 champs sur Forever, 17 sur le jeu actuel : repéré à sa forme ; absent si le journal n'est pas avancé."""
    f = combatlog.split_fields(WOLF.splitlines()[2].split("  ", 1)[1])
    assert advanced_end(f, 9) == 28 and f[28:32] == ["5", "6", "-1", "1"]
    plain = ["SWING_DAMAGE", "a", "b", "0x1", "0x0", "c", "d", "0x1", "0x0", "12", "15", "-1", "1"]
    assert advanced_end(plain, 9) == 9


WOLF_ID = "Creature-0-6848-0-43943-1131-000091915C"
BEAR_ID = "Creature-0-6848-0-43943-1196-0000118B14"


def test_positions_for_the_map():
    """Positions du bloc avancé : joueurs du groupe et monstres hostiles (pas les familiers ni les inconnus), au plus
    une toutes les 4 s sur place ; mort des monstres ; le boss reconnu à son nom."""
    tracks = details()["tracks"]
    units = tracks["units"]
    assert set(units) == {ALESHKA, HOLLIE, WOLF_ID, BEAR_ID}
    wolf, bear, aleshka = units[WOLF_ID], units[BEAR_ID], units[ALESHKA]
    assert wolf["kind"] == "mob" and wolf["npc"] == 1131 and wolf["name"] == "Loup blanc"
    assert wolf["pts"][0] == [0.0, -5377.1, -667.9, 1426] and wolf["died"] == 14.1
    assert all(b[0] - a[0] >= 4 for a, b in zip(wolf["pts"], wolf["pts"][1:]))  # immobile : toutes les 4 s
    assert bear["kind"] == "boss" and bear["npc"] == 1196 and bear["died"] == 73.2
    assert aleshka["kind"] == "player" and aleshka["pts"][0] == [0.0, -5380.7, -668.5, 1426] and "died" not in aleshka


def test_map_outline_splits_paths():
    """Fond de la carte : un trajet par unité et par étage, coupé après un long silence ou un saut."""
    unit = {"pts": [[0, 0, 0, 1], [1, 0.5, 0, 1], [2, 3, 0, 1], [30, 6, 0, 1], [31, 100, 0, 1], [32, 0, 0, 2]]}
    assert map_outline([{"units": {"a": unit}}]) == {"1": [[0, 0, 3, 0], [6, 0], [100, 0]], "2": [[0, 0]]}


def test_floors_from_the_game_maps(monkeypatch):
    """Forever n'écrit pas la carte des donjons : chaque position va sur un plan qui la contient, sans changer d'étage
    sans raison (ici aucun plan dessiné : on reste sur le grand) ; une carte déjà connue est gardée, une position hors
    plan aussi."""
    monkeypatch.setattr(webreplay, "floor_grids", lambda: {})
    floors = {1: {"bounds": [0, 0, 10, 10]}, 2: {"bounds": [0, 0, 100, 100]}}
    pts = [[0, 5, 5, 1426], [1, 50, 50, 1426], [2, 5, 5, 1426], [3, 5, 5, 1], [4, 500, 5, 1426]]
    out = assign_floors({"t0": 0, "units": {"a": {"pts": pts}}}, floors)["units"]["a"]["pts"]
    assert [p[3] for p in out] == [2, 2, 1, 1, 1426]  # vers le plan connu dès qu'il contient la position
    # Seul le petit plan contient la position : c'est lui, même seul.
    out = assign_floors({"t0": 0, "units": {"a": {"pts": [[0, 5, 5, 0]]}}}, floors)["units"]["a"]["pts"]
    assert out[0][3] == 1
    # Plans livrés avec le site (tools/dungeon_maps.py) : rectangle du monde et taille de chaque image.
    maps = dungeon_maps()
    assert maps and all(m["bounds"][0] < m["bounds"][2] and m["bounds"][1] < m["bounds"][3] for m in maps.values())
    assert {m["instance"] for m in maps.values()} >= {36, 189, 230}  # Mortemines, Monastère écarlate, Rochenoire
    # Clarté des plans pour les instances à plusieurs étages (Rochenoire : 242 et 243).
    grids = floor_grids()
    assert {242, 243} <= set(grids) and 225 not in grids  # La Prison n'a qu'un plan
    assert all(len(data) == w * h for w, h, data in grids.values())


def test_stacked_floors_follow_the_drawn_rooms(monkeypatch):
    """Deux étages superposés (même rectangle) : l'étage 1 dessine sa salle à l'ouest, l'étage 2 à l'est. Le groupe
    qui va d'ouest en est passe du 1 au 2 ; un point isolé plus clair sur l'autre plan ne fait pas changer d'étage."""
    w = h = 10  # colonne 0 : y max (ouest), colonne 9 : y min (est)
    west = bytes((200 if col < 5 else 60) for _row in range(h) for col in range(w))
    east = bytearray((60 if col < 5 else 200) for _row in range(h) for col in range(w))
    east[0 * w + 2] = 255  # une tache claire dans l'ouest du plan 2, rangée du haut (x max)
    monkeypatch.setattr(webreplay, "floor_grids", lambda: {1: (w, h, west), 2: (w, h, bytes(east))})
    floors = {1: {"bounds": [0, 0, 100, 100]}, 2: {"bounds": [0, 0, 100, 100]}}
    walk = [[t, 50, 90 - t * 8, 0] for t in range(11)]  # y 90 → 10 : d'ouest en est
    out = assign_floors({"t0": 0, "units": {"a": {"pts": walk}}}, floors)["units"]["a"]["pts"]
    seen = [p[3] for p in out]
    assert seen[0] == 1 and seen[-1] == 2 and seen == sorted(seen)  # un seul changement d'étage
    # Rester dans la salle ouest en passant par la tache (x 95, y 75) : pas de saut.
    stay = [[t, 95 if t == 3 else 50, 75, 0] for t in range(6)]
    out = assign_floors({"t0": 0, "units": {"a": {"pts": stay}}}, floors)["units"]["a"]["pts"]
    assert {p[3] for p in out} == {1}


def test_forever_icons_and_weapons():
    """Icônes lues dans le client de Forever : talents d'origine (Connexion spirituelle), Peste dévorante (sort de
    base de Forever) ; l'attaque et les tirs prennent l'icône de l'arme portée."""
    from wowplanner.gameicons import item_icon, spell_icon, weapon_icons

    assert spell_icon(15271).endswith("/136188.jpg") and spell_icon(19277).endswith("/252997.jpg")
    assert spell_icon(999999999) is None
    info = {"gear": [[0, 10504, 60], [15, 12784, 63], [17, 18738, 63]]}
    assert weapon_icons(info) == {0: item_icon(12784), 75: item_icon(18738), 3018: item_icon(18738),
                                  5019: item_icon(18738), 2764: item_icon(18738)}
    assert weapon_icons({}) == {}


def test_damage_healing_and_taken_from_a_real_forever_log():
    d = details()
    trash, boss = d["segments"]
    assert trash["kind"] == "trash" and trash["name"] == "Trash 1"
    assert boss == {**boss, "kind": "boss", "name": "Ours Griffeglace", "success": True}

    dmg = {row[0]: row for row in d["damage"][trash["key"]][ALESHKA]}
    # Dégâts réellement infligés (dernier tick de Plaie : 6 dont 2 de trop), DoT et sort direct additionnés.
    assert dmg[980][2:4] == [16, 5] and dmg[172][2:4] == [30, 3] and dmg[707][2:4] == [29, 3]
    assert dmg[695][2:4] == [43, 2]
    # Le familier compte pour sa maîtresse, chaque coup une seule fois (SWING_DAMAGE + SWING_DAMAGE_LANDED).
    assert dmg[-1][1:4] == ["Familier : Attaque", 38, 7]
    # Coup du loup sur Aleshka : vu deux fois, compté une.
    assert d["taken"][trash["key"]][ALESHKA] == [["Loup blanc", "Attaque", 12, 1]]

    hollie = {row[0]: row for row in d["damage"][boss["key"]][HOLLIE]}
    assert hollie[2767][2:4] == [95, 2]  # 91, puis 4 sur les 91 du coup fatal (87 de trop)
    assert hollie[19277][2:4] == [69, 1]
    assert d["healing"][boss["key"]][HOLLIE] == [[19277, "Peste dévorante", 7, 1, 0, 7]]  # 69 dont 62 en trop
    assert d["taken"][boss["key"]][HOLLIE] == [["Ours Griffeglace", "Attaque", 14, 2]]
    assert d["deaths"] == [{"guid": HOLLIE, "ts": d["deaths"][0]["ts"], "by": "Ours Griffeglace"}]
    # Sort offensif qui soigne aussi son lanceur : rangé avec les sorts offensifs.
    assert d["spell_info"]["19277"] == {"name": "Peste dévorante", "school": "shadow", "target": "enemy"}
    assert sum(d["timeline"]["damage"][HOLLIE][boss["key"]]) == 95 + 69
    assert sum(d["timeline"]["healing"][HOLLIE][boss["key"]]) == 7


def test_casts_cast_times_and_effects():
    d = details()
    trash, boss = d["segments"]
    casts = {row[0]: row[2] for row in d["casts"][trash["key"]][ALESHKA]}
    assert casts == {172: 1, 980: 1, 707: 1, 695: 2, 1120: 1}
    events = {(e[1], e[2]) for e in d["events"][trash["key"]][ALESHKA]}
    assert (172, 1.7) in events and (707, 1.74) in events and (980, 0) in events
    corruption = next(e for e in d["events"][trash["key"]][ALESHKA] if e[1] == 172)
    assert abs(corruption[3] - 9.965) < 0.01 and corruption[4] == "ok"  # posée à 32.978, retirée à 42.943
    # Hollie lance ses deux sorts avant le premier coup : rangés au début du combat, avec la durée de leur effet.
    hollie = {e[1]: e for e in d["events"][boss["key"]][HOLLIE]}
    assert abs(hollie[2767][3] - 6.055) < 0.01 and abs(hollie[19277][3] - 4.52) < 0.01


def test_stored_and_shown_on_the_site(tmp_path):
    """L'analyse réelle rangée en base devient les détails du run (pas la démo) ; pages du run et d'un joueur ;
    un envoi analysé par une version plus ancienne est relancé au démarrage."""
    import asyncio
    import time

    import pytest

    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.db import Database
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    now = int(time.time())
    analysis = combatlog.parse_lines((HEAD + WOLF_GROUP + BEAR).splitlines(keepends=True),
                                     combatlog.Clock(60, MTIME)).as_dict()
    upload = db.add_combat_upload(1, "a" * 64, "WoWCombatLog-x.txt", 1, 1, "x.gz", 60, 0, now)
    (run_id,) = db.store_combat_analysis(upload, analysis, now)
    run = db.combat_run(run_id)
    assert run["details"]["segments"][1]["name"] == "Ours Griffeglace" and not run["details"].get("demo")
    assert db.combat_pending_uploads() == []
    db.conn.execute("UPDATE combat_uploads SET analysis = 1 WHERE id = ?", (upload,))
    assert [r["id"] for r in db.combat_pending_uploads()] == [upload]

    site = WebSite(db, lambda: None)
    pages = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as s:
            for key, path in (("run", f"/journaux/{run_id}"), ("boss", f"/journaux/{run_id}?section=s2"),
                              ("player", f"/journaux/{run_id}/joueur/{ALESHKA}"),
                              ("carte", f"/journaux/{run_id}/carte.json")):
                async with s.get(f"http://127.0.0.1:{port}{path}") as r:
                    pages[key] = (r.status, await r.text())
            async with s.get(f"http://127.0.0.1:{port}/static/roles/tank.png") as r:
                pages["icon"] = (r.status, r.headers["Content-Type"])
            async with s.get(f"http://127.0.0.1:{port}/static/roles/x.png") as r:
                pages["missing"] = (r.status, "")
        await site.stop()

    asyncio.run(scenario())
    assert pages.pop("missing")[0] == 404 and pages["icon"] == (200, "image/png")  # icônes de rôle du jeu
    assert all(status == 200 for status, _ in pages.values())
    assert "Aleshka" in pages["run"][1] and "Ours Griffeglace" in pages["run"][1] and "démo" not in pages["run"][1]
    assert "Hollie" in pages["boss"][1] and "Familier : Attaque" in pages["player"][1]
    # Onglet Carte : positions rangées à part (pas dans les détails), servies en JSON à l'ouverture de l'onglet.
    assert 'data-src="/journaux/' in pages["run"][1] and "tracks" not in run["details"]
    carte = json.loads(pages["carte"][1])
    assert {u["kind"] for u in carte["units"]} == {"player", "mob", "boss"}
    assert [s["name"] for s in carte["segments"]] == ["Trash 1", "Ours Griffeglace"] and "1426" in carte["background"]
    # Panneau Combat : lancers des joueurs (heure, joueur, sort, interrompu), sorts avec icône, dégâts par tranche.
    assert [c[1:] for c in carte["casts"] if c[1] == HOLLIE][:2] == [[HOLLIE, 2767, 0], [HOLLIE, 19277, 0]]
    assert carte["spells"]["19277"][0] == "Peste dévorante" and carte["spells"]["19277"][1].endswith("/252997.jpg")
    assert carte["meter"]["step"] == 5 and HOLLIE in carte["meter"]["damage"]
    # Un perso suivi : ses dégâts par sort sur chaque combat (Mot de l'ombre : Douleur, 95 sur l'ours).
    assert [2767, 95] in carte["meter"]["spells"]["damage"]["s2"][HOLLIE]
    db.close()


def test_real_log_untouched():
    """Le vrai journal tel quel : seul Hollie (moi) est du groupe ; Aleshka, à côté, n'apparaît nulle part ; personne
    ne meurt ; le nom de Forever (prénom et nom) est retrouvé tel que le site le connaît."""
    run = combatlog.parse_lines((HEAD + WOLF + BEAR).splitlines(keepends=True), combatlog.Clock(60, MTIME)).runs[0]
    d = run.as_dict()["details"]
    assert list(run.players) == [HOLLIE] and d["deaths"] == []
    assert [s["name"] for s in d["segments"]] == ["Ours Griffeglace"]
    assert combatlog.player_name(run.players[HOLLIE]) == "Hollie Tétine"
    assert combatlog.player_name("Elwyn-Forever") == "Elwyn" and combatlog.player_name("Grom") == "Grom"


# Vraie ligne COMBATANT_INFO de Hollie (Monastère écarlate, début du combat contre Hérode), recopiée telle quelle.
COMBATANT = "12/3/2026 17:02:40.0000  " + (
    "COMBATANT_INFO,Player-6939-00C59D62,1,39,43,147,130,204,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,656,1487,[(105833,130562,5),(105825,130554,2),(105821,130550,3),(105830,130559,1),(105831,130560,4),(105826,130555,1),(105829,130558,1),(110851,137843,2),(105818,130547,5),(105823,130552,4),(105820,130549,1),(105819,130548,2),(105817,130546,1)],(0,0,0,0),[(10289,32,(),(12735),()),(7746,40,(),(),()),(7712,39,(),(),()),(2575,10,(),(),()),(9623,37,(),(),()),(274605,40,(),(),()),(279878,41,(),(),()),(287007,44,(),(),()),(9448,34,(),(),()),(10003,43,(),(),()),(273806,26,(),(),()),(273031,32,(),(),()),(273298,23,(),(),()),(280766,33,(),(),()),(9605,32,(),(),()),(273040,33,(),(),()),(0,0,(),(),()),(274919,40,(),(),()),(0,0,(),(),())],[Player-6939-00C59D62,1326159,1],1,0,0,0") + "\n"


def test_combatant_info():
    """Talents (nœuds de l'arbre), équipement avec le niveau de chaque objet, stats et effets, depuis le journal."""
    p = details(DEATH + COMBATANT)["players"][HOLLIE]
    assert p["stats"] == {"str": 39, "agi": 43, "sta": 147, "int": 130, "spi": 204, "armor": 656}
    assert sum(r for _, r in p["nodes"]) == 32 and [105833, 5] in p["nodes"]
    assert [0, 10289, 32] in p["gear"] and not any(g[0] in (16, 18) for g in p["gear"])  # main gauche, tabard vides
    assert p["ilvl"] == 36  # sans la chemise (niveau 10)
    assert p["auras"] == [1326159]


def test_player_talents_from_nodes_or_armory():
    from wowplanner.webcombat import player_talents

    def tree(name, nodes):
        return {"class": "pretre", "name": name, "nodes": [{"id": n, "talent": n + 1000} for n in nodes]}
    trees = [tree("Discipline", [1, 2]), tree("Sacré", [3]), tree("Magie de l'ombre", [4, 5]),
             {"class": "mage", "name": "Feu", "nodes": [{"id": 9, "talent": 1009}]}]
    p = player_talents({"nodes": [[4, 5], [5, 3], [1, 2]], "class": "mage"}, trees)  # le journal l'emporte
    assert (p["class"], p["points"], p["spec"]) == ("pretre", [2, 0, 8], "Magie de l'ombre")
    assert p["ranks"] == {1004: 5, 1005: 3, 1001: 2}
    a = player_talents({"class": "pretre", "talent_ids": [[1003, 4]]}, trees)  # armurerie
    assert (a["points"], a["spec"]) == ([0, 4, 0], "Sacré")
    assert player_talents({"ilvl": 30}, trees) == {"ilvl": 30}


def test_infer_role_and_class_icon():
    """Rôle tenu pendant le run : ce que le joueur a fait, puis sa spé, puis les coups encaissés."""
    from wowplanner.webcombat import class_icon, infer_role

    details = {
        "damage": {"s1": {"A": [[1, "x", 100, 1]], "B": [[1, "x", 9000, 1]], "C": [[1, "x", 3000, 1]],
                          "D": [[1, "x", 2000, 1]], "E": [[1, "x", 2500, 1]]}},
        "healing": {"s1": {"A": [[2, "y", 30000, 1]], "B": [[2, "y", 500, 1]]}},
        "taken": {"s1": {"C": [["Mob", "Attaque", 50000, 1]], "D": [["Mob", "Attaque", 9000, 1]],
                         "E": [["Mob", "Attaque", 8000, 1]]}},
        "auras": {"s1": {"E": [[5487, "Forme d’ours", "buff", 1, 300], [768, "Forme de félin", "buff", 1, 20]]}},
    }
    # Druide Équilibre qui soigne (vu sur un vrai run) : heal, quelle que soit sa spé.
    assert infer_role({"class": "druide", "spec": "Equilibre"}, "A", details) == "heal"
    assert infer_role({"class": "pretre", "spec": "Magie de l'ombre"}, "B", details) == "dps"
    assert infer_role({"class": "guerrier", "spec": "Armes"}, "C", details) == "tank"  # encaisse bien plus
    assert infer_role({"class": "guerrier", "spec": "Protection"}, "D", details) == "tank"
    assert infer_role({"class": "druide", "spec": "Combat farouche"}, "E", details) == "tank"  # surtout en ours
    assert infer_role({}, "Z", {}) is None
    assert "classicon_priest" in class_icon("pretre") and class_icon(None) == ""


def test_spell_table_with_zero_total():
    """Un joueur à 0 dans la sélection (soins à 0) : la page ne plante pas sur la part de chaque sort."""
    from wowplanner.webcombat import spell_table
    html = spell_table({48: [48, "Soins", 0, 0, 0, 0]}, 0)
    assert "0.0%" in html
