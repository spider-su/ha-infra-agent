"""Built-in source providers and their small static registry."""
from .http import HttpProvider
from .dns import DnsProvider
from .ha_meter import HomeAssistantMeterProvider
from .calculated_meter import CalculatedMeterProvider
from .investory import InvestoryPostgresProvider
from .kubernetes import KubernetesProvider
from .ping import PingProvider, PresenceProvider
from .solarman import SolarmanProvider
from .speedtest import SpeedtestProvider

PROVIDERS = {
    "ping": PingProvider(),
    "http": HttpProvider(),
    "dns": DnsProvider(),
    "home_assistant_meter": HomeAssistantMeterProvider(),
    "calculated_meter": CalculatedMeterProvider(),
    "kubernetes": KubernetesProvider(),
    "investory_postgres": InvestoryPostgresProvider(),
    "solarman": SolarmanProvider(),
    "speedtest": SpeedtestProvider(),
    "presence": PresenceProvider(),
}

__all__ = ["PROVIDERS", "PingProvider", "HttpProvider", "HomeAssistantMeterProvider", "CalculatedMeterProvider", "KubernetesProvider",
           "InvestoryPostgresProvider", "SolarmanProvider", "SpeedtestProvider", "PresenceProvider"]
