"""
Terran Siege Tank Bot
Build order: SCV -> Supply Depot -> Barracks -> Refinery x2 -> Factory -> Tech Lab -> Siege Tanks
Attack logic: merge sort tanks by distance to target, send closest first.
"""
from typing import List

from sc2 import maps
from sc2.bot_ai import BotAI
from sc2.data import Difficulty, Race
from sc2.ids.unit_typeid import UnitTypeId
from sc2.main import run_game
from sc2.player import Bot, Computer
from sc2.position import Point2
from sc2.unit import Unit
from sc2.units import Units


def _merge(left: List[Unit], right: List[Unit], target: Point2) -> List[Unit]:
    result: List[Unit] = []
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i].distance_to(target) <= right[j].distance_to(target):
            result.append(left[i])
            i += 1
        else:
            result.append(right[j])
            j += 1
    result.extend(left[i:])
    result.extend(right[j:])
    return result


def merge_sort_by_distance(units: List[Unit], target: Point2) -> List[Unit]:
    """Return units sorted ascending by distance to target using merge sort."""
    if len(units) <= 1:
        return units
    mid = len(units) // 2
    left = merge_sort_by_distance(units[:mid], target)
    right = merge_sort_by_distance(units[mid:], target)
    return _merge(left, right, target)


class SiegeTankBot(BotAI):

    def select_target(self) -> Point2:
        if self.enemy_structures:
            return self.enemy_structures.closest_to(self.start_location).position
        if self.enemy_units:
            return self.enemy_units.closest_to(self.start_location).position
        return self.enemy_start_locations[0]

    async def on_step(self, iteration: int):
        cc_group: Units = self.townhalls(UnitTypeId.COMMANDCENTER)

        # No command center left — charge with everything remaining
        if not cc_group:
            target = self.structures.random_or(self.enemy_start_locations[0]).position
            for unit in self.workers | self.units(UnitTypeId.SIEGETANK):
                unit.attack(target)
            return

        cc: Unit = cc_group.first

        # --- Economy ---
        if self.can_afford(UnitTypeId.SCV) and cc.is_idle:
            if self.supply_workers + self.already_pending(UnitTypeId.SCV) < 22:
                cc.train(UnitTypeId.SCV)

        elif self.supply_left < 4 and self.already_pending(UnitTypeId.SUPPLYDEPOT) < 2:
            if self.can_afford(UnitTypeId.SUPPLYDEPOT):
                await self.build(UnitTypeId.SUPPLYDEPOT, near=cc.position.towards(self.game_info.map_center, 8))

        # --- Build order ---
        # Barracks (requires Supply Depot)
        if self.structures(UnitTypeId.SUPPLYDEPOT):
            if not self.structures(UnitTypeId.BARRACKS) and not self.already_pending(UnitTypeId.BARRACKS):
                if self.can_afford(UnitTypeId.BARRACKS):
                    await self.build(UnitTypeId.BARRACKS, near=cc.position.towards(self.game_info.map_center, 8))

        # Refineries (requires Barracks started)
        if self.structures(UnitTypeId.BARRACKS) and self.gas_buildings.amount < 2:
            if self.can_afford(UnitTypeId.REFINERY):
                for vg in self.vespene_geyser.closer_than(10, cc):
                    if self.gas_buildings.filter(lambda u: u.distance_to(vg) < 1):
                        continue
                    worker: Unit = self.select_build_worker(vg)
                    if worker:
                        worker.build_gas(vg)
                    break

        # Factory (requires Barracks complete)
        if self.structures(UnitTypeId.BARRACKS).ready:
            if not self.structures(UnitTypeId.FACTORY) and not self.already_pending(UnitTypeId.FACTORY):
                if self.can_afford(UnitTypeId.FACTORY):
                    await self.build(UnitTypeId.FACTORY, near=cc.position.towards(self.game_info.map_center, 12))

        # Tech Lab on Factory (required for Siege Tank)
        for factory in self.structures(UnitTypeId.FACTORY).ready.idle:
            if not factory.has_add_on:
                if self.can_afford(UnitTypeId.FACTORYTECHLAB):
                    factory.build(UnitTypeId.FACTORYTECHLAB)

        # Train Siege Tanks
        for factory in self.structures(UnitTypeId.FACTORY).ready.idle:
            if factory.has_add_on and self.can_afford(UnitTypeId.SIEGETANK):
                factory.train(UnitTypeId.SIEGETANK)

        # --- Attack with merge-sorted tanks ---
        # Every 100 steps send all tanks to the best target, sorted closest-first
        tanks: List[Unit] = list(self.units(UnitTypeId.SIEGETANK))
        if tanks:
            target: Point2 = self.select_target()
            sorted_tanks = merge_sort_by_distance(tanks, target)
            if iteration % 100 == 0 and len(sorted_tanks) >= 5:
                # Mass push: all tanks ordered by proximity to target
                for tank in sorted_tanks:
                    tank.attack(target)
            else:
                # Between pushes: keep idle tanks moving toward target
                for tank in sorted_tanks:
                    if tank.is_idle:
                        tank.attack(target)

        # --- Worker upkeep ---
        for refinery in self.gas_buildings:
            if refinery.assigned_harvesters < refinery.ideal_harvesters:
                nearby: Units = self.workers.closer_than(10, refinery)
                if nearby:
                    nearby.random.gather(refinery)

        for scv in self.workers.idle:
            scv.gather(self.mineral_field.closest_to(cc))


def main():
    run_game(
        maps.get("(2)CatalystLE"),
        [
            Bot(Race.Terran, SiegeTankBot()),
            Computer(Race.Zerg, Difficulty.Easy),
        ],
        realtime=False,
    )


if __name__ == "__main__":
    main()
