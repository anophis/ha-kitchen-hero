"""Base entity: one device per household."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KitchenHeroCoordinator


class KitchenHeroEntity(CoordinatorEntity[KitchenHeroCoordinator]):
    """Entity bound to the household device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: KitchenHeroCoordinator) -> None:
        """Attach to the household device."""
        super().__init__(coordinator)
        household = coordinator.data.household if coordinator.data else {}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.household_id)},
            name=household.get("name") or "Kitchen Hero",
            manufacturer="Kitchen Hero",
            entry_type=DeviceEntryType.SERVICE,
        )
