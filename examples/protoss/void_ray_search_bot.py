"""
Protoss Void Ray bot with BFS map search.

Build order: Nexus -> Pylon -> Gateway -> Cybernetics Core -> Assimilators -> Stargates -> Void Rays

Attack logic:
  - If enemy units/structures are visible: attack the closest attackable target.
  - Otherwise: use BFS to explore unseen map sectors and move Void Rays toward
    the next frontier, systematically covering the map until the enemy is found.
"""

import collections

from sc2 import maps
from sc2.bot_ai import BotAI
from sc2.data import Difficulty, Race
from sc2.ids.ability_id import AbilityId
from sc2.ids.unit_typeid import UnitTypeId
from sc2.main import run_game
from sc2.player import Bot, Computer
from sc2.position import Point2

SECTOR_SIZE = 16  # Divide the map into 16x16 tile sectors for BFS
ATTACK_THRESHOLD = 3  # Minimum Void Rays before attacking


class VoidRaySearchBot(BotAI):

    async def on_start(self):
        # BFS state: queue of (sector_x, sector_y) tuples, visited set
        self._visited: set = set()
        self._bfs_queue: collections.deque = collections.deque()
        self._scout_target: Point2 | None = None

        # Seed BFS from our start location outward
        start_sector = self._pos_to_sector(self.start_location)
        self._bfs_queue.append(start_sector)
        self._visited.add(start_sector)

    # ------------------------------------------------------------------
    # BFS helpers
    # ------------------------------------------------------------------

    def _pos_to_sector(self, pos: Point2) -> tuple[int, int]:
        return (int(pos.x // SECTOR_SIZE), int(pos.y // SECTOR_SIZE))

    def _sector_to_pos(self, sector: tuple[int, int]) -> Point2:
        return Point2((sector[0] * SECTOR_SIZE + SECTOR_SIZE / 2, sector[1] * SECTOR_SIZE + SECTOR_SIZE / 2))

    def _sector_neighbors(self, sector: tuple[int, int]) -> list[tuple[int, int]]:
        x, y = sector
        w = int(self.game_info.map_size.width // SECTOR_SIZE)
        h = int(self.game_info.map_size.height // SECTOR_SIZE)
        return [
            (nx, ny)
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
            if 0 <= nx < w and 0 <= ny < h
        ]

    def _bfs_next_sector(self) -> Point2:
        """Return the center of the next unvisited BFS sector, expanding the frontier."""
        while self._bfs_queue:
            sector = self._bfs_queue.popleft()
            for neighbor in self._sector_neighbors(sector):
                if neighbor not in self._visited:
                    self._visited.add(neighbor)
                    self._bfs_queue.append(neighbor)
            return self._sector_to_pos(sector)
        # BFS exhausted — fall back to enemy spawn
        return self.enemy_start_locations[0]

    def _find_attack_target(self) -> Point2:
        """
        Primary attack target selection:
          1. Nearest visible attackable enemy (closest to army center).
          2. Next BFS sector if nothing is visible.
        """
        voidrays = self.units(UnitTypeId.VOIDRAY)
        army_center = voidrays.center if voidrays else self.start_location

        enemies = (self.enemy_units | self.enemy_structures).filter(lambda u: u.can_be_attacked)
        if enemies:
            # Reset scout target when enemies become visible so BFS stays fresh
            self._scout_target = None
            return enemies.closest_to(army_center).position

        # Advance BFS only when the current scout target has been reached or not set
        if self._scout_target is None or army_center.distance_to(self._scout_target) < SECTOR_SIZE:
            self._scout_target = self._bfs_next_sector()
        return self._scout_target

    # ------------------------------------------------------------------
    # Build helpers
    # ------------------------------------------------------------------

    async def _build_supply(self, nexus):
        if (
            self.supply_left < 4
            and self.already_pending(UnitTypeId.PYLON) < 2
            and self.can_afford(UnitTypeId.PYLON)
        ):
            await self.build(UnitTypeId.PYLON, near=nexus)

    async def _build_production(self):
        if not self.structures(UnitTypeId.PYLON).ready:
            return
        pylon = self.structures(UnitTypeId.PYLON).ready.random

        if not self.structures(UnitTypeId.GATEWAY) and self.already_pending(UnitTypeId.GATEWAY) == 0:
            if self.can_afford(UnitTypeId.GATEWAY):
                await self.build(UnitTypeId.GATEWAY, near=pylon)
            return

        if self.structures(UnitTypeId.GATEWAY).ready and not self.structures(UnitTypeId.CYBERNETICSCORE):
            if self.already_pending(UnitTypeId.CYBERNETICSCORE) == 0 and self.can_afford(UnitTypeId.CYBERNETICSCORE):
                await self.build(UnitTypeId.CYBERNETICSCORE, near=pylon)
            return

        if self.structures(UnitTypeId.CYBERNETICSCORE).ready:
            stargates_total = (
                self.structures(UnitTypeId.STARGATE).amount + self.already_pending(UnitTypeId.STARGATE)
            )
            if stargates_total < 2 and self.can_afford(UnitTypeId.STARGATE):
                await self.build(UnitTypeId.STARGATE, near=pylon)

    def _build_gas(self):
        if not self.structures(UnitTypeId.CYBERNETICSCORE):
            return
        for nexus in self.townhalls.ready:
            for vg in self.vespene_geyser.closer_than(15, nexus):
                if not self.can_afford(UnitTypeId.ASSIMILATOR):
                    return
                if self.gas_buildings.closer_than(1, vg):
                    continue
                worker = self.select_build_worker(vg.position)
                if worker:
                    worker.build_gas(vg)

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    async def on_step(self, iteration: int):
        if not self.townhalls.ready:
            for worker in self.workers:
                worker.attack(self.enemy_start_locations[0])
            return

        nexus = self.townhalls.ready.random

        await self.distribute_workers()

        # Probes
        if self.supply_workers + self.already_pending(UnitTypeId.PROBE) < self.townhalls.amount * 16:
            if nexus.is_idle and self.can_afford(UnitTypeId.PROBE):
                nexus.train(UnitTypeId.PROBE)

        await self._build_supply(nexus)
        await self._build_production()
        self._build_gas()

        # Train Void Rays from idle Stargates
        for sg in self.structures(UnitTypeId.STARGATE).ready.idle:
            if self.can_afford(UnitTypeId.VOIDRAY):
                sg.train(UnitTypeId.VOIDRAY)

        # Attack with Void Rays once we have enough
        voidrays = self.units(UnitTypeId.VOIDRAY)
        if voidrays.amount >= ATTACK_THRESHOLD:
            target = self._find_attack_target()
            for vr in voidrays:
                if vr.weapon_cooldown > 0:
                    vr(AbilityId.EFFECT_VOIDRAYPRISMATICALIGNMENT)
                vr.attack(target)


def main():
    run_game(
        maps.get("(2)CatalystLE"),
        [
            Bot(Race.Protoss, VoidRaySearchBot()),
            Computer(Race.Protoss, Difficulty.Easy),
        ],
        realtime=False,
    )


if __name__ == "__main__":
    main()
