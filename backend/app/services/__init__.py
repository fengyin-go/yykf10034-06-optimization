"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.event import EventService
from app.services.team import TeamService
from app.services.schedule import ScheduleService
from app.services.score import ScoreService
from app.services.score_batch import ScoreBatchService
from app.services.ranking import RankingService
from app.services.protest import ProtestService
from app.services.venue import VenueService
from app.services.referee import RefereeService
from app.services.equipment import EquipmentService
from app.services.volunteer import VolunteerService
from app.services.media import MediaService
from app.services.broadcast import BroadcastService
from app.services.ceremony import CeremonyService
from app.services.doping import DopingService
from app.services.medical import MedicalService
from app.services.security import SecurityService
from app.services.ticket import TicketService
from app.services.sponsor import SponsorService
from app.services.team_checkin import TeamCheckinService
from app.services.certificate import CertificateService

SERVICES: dict[str, BaseModuleService] = {
    "event": EventService(),
    "team": TeamService(),
    "schedule": ScheduleService(),
    "score": ScoreService(),
    "score_batch": ScoreBatchService(),
    "ranking": RankingService(),
    "protest": ProtestService(),
    "venue": VenueService(),
    "referee": RefereeService(),
    "equipment": EquipmentService(),
    "volunteer": VolunteerService(),
    "media": MediaService(),
    "broadcast": BroadcastService(),
    "ceremony": CeremonyService(),
    "doping": DopingService(),
    "medical": MedicalService(),
    "security": SecurityService(),
    "ticket": TicketService(),
    "sponsor": SponsorService(),
    "team_checkin": TeamCheckinService(),
    "certificate": CertificateService(),
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
