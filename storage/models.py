"""Modèles de base de données — Agent IA d'analyse de paris sportifs.

Référence : SPEC_TECHNIQUE_v2.md, section 5.1
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Classe de base pour tous les modèles SQLAlchemy."""


# ---------------------------------------------------------------------------
# Tables de référence
# ---------------------------------------------------------------------------


class Competition(Base):
    __tablename__ = "competition"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nom: Mapped[str] = mapped_column(String(255), nullable=False)
    pays: Mapped[str | None] = mapped_column(String(100), nullable=True)
    niveau: Mapped[str | None] = mapped_column(String(50), nullable=True)

    teams: Mapped[list["Team"]] = relationship(back_populates="competition")
    matches: Mapped[list["Match"]] = relationship(back_populates="competition")


class Team(Base):
    __tablename__ = "team"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nom: Mapped[str] = mapped_column(String(255), nullable=False)
    competition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("competition.id"), nullable=True
    )
    alias: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=list)
    # alias : liste de variantes de nom connues, alimentée au fil des rapprochements

    competition: Mapped["Competition | None"] = relationship(back_populates="teams")


class Referee(Base):
    __tablename__ = "referee"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nom: Mapped[str] = mapped_column(String(255), nullable=False)
    moyenne_cartons_saison: Mapped[float | None] = mapped_column(Float, nullable=True)


class BookmakerProfile(Base):
    __tablename__ = "bookmaker_profile"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nom: Mapped[str] = mapped_column(String(100), nullable=False)
    une_selection_par_match: Mapped[bool] = mapped_column(Boolean, default=True)
    marches_disponibles: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Player(Base):
    __tablename__ = "player"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    team_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("team.id"), nullable=False
    )
    nom: Mapped[str] = mapped_column(String(255), nullable=False)
    poste: Mapped[str | None] = mapped_column(String(50), nullable=True)


# ---------------------------------------------------------------------------
# Tables transactionnelles
# ---------------------------------------------------------------------------


class Match(Base):
    __tablename__ = "match"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    competition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("competition.id"), nullable=False
    )
    team_domicile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("team.id"), nullable=False
    )
    team_exterieur_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("team.id"), nullable=False
    )
    referee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("referee.id"), nullable=True
    )
    coup_envoi: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    statut: Mapped[str] = mapped_column(String(50), default="en_attente_extraction")
    phase_competition: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_confirmation: Mapped[str | None] = mapped_column(String(50), nullable=True)

    competition: Mapped["Competition"] = relationship(back_populates="matches")


class CaptureUpload(Base):
    __tablename__ = "capture_upload"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    utilisateur_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    fichier_reference: Mapped[str] = mapped_column(String(500), nullable=False)
    uploaded_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    statut_extraction: Mapped[str] = mapped_column(
        String(50), default="en_attente"
    )  # en_attente, extrait, confirme, rejete


class ExtractionResult(Base):
    __tablename__ = "extraction_result"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    capture_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("capture_upload.id"), nullable=False
    )
    match_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("match.id"), nullable=True
    )
    equipe_domicile_texte_brut: Mapped[str] = mapped_column(String(255), nullable=False)
    equipe_exterieure_texte_brut: Mapped[str] = mapped_column(String(255), nullable=False)
    competition_texte_brut: Mapped[str | None] = mapped_column(String(255), nullable=True)
    marche: Mapped[str] = mapped_column(String(50), nullable=False)
    selection: Mapped[str] = mapped_column(String(255), nullable=False)
    cote_extraite: Mapped[float] = mapped_column(Float, nullable=False)
    heure_coup_envoi_texte_brut: Mapped[str | None] = mapped_column(String(100), nullable=True)
    niveau_confiance_extraction: Mapped[str] = mapped_column(String(20), nullable=False)
    elements_illisibles: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=list)
    confirme_par_utilisateur: Mapped[bool] = mapped_column(Boolean, default=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class OddsSnapshot(Base):
    __tablename__ = "odds_snapshot"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("match.id"), nullable=False
    )
    marche: Mapped[str] = mapped_column(String(50), nullable=False)
    selection: Mapped[str] = mapped_column(String(255), nullable=False)
    cote: Mapped[float] = mapped_column(Float, nullable=False)
    capture_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    source: Mapped[str] = mapped_column(String(50), default="capture_utilisateur")
    extraction_result_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("extraction_result.id"), nullable=True
    )


class Analysis(Base):
    __tablename__ = "analysis"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("match.id"), nullable=False
    )
    marche: Mapped[str] = mapped_column(String(50), nullable=False)
    selection: Mapped[str] = mapped_column(String(255), nullable=False)
    probabilite: Mapped[float] = mapped_column(Float, nullable=False)
    niveau_confiance: Mapped[str] = mapped_column(String(20), nullable=False)
    facteurs_cles: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=list)
    donnees_manquantes: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=list)
    justification: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_agent: Mapped[str] = mapped_column(String(50), nullable=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class IntegrityRisk(Base):
    __tablename__ = "integrity_risk"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("match.id"), nullable=False
    )
    niveau_risque: Mapped[str] = mapped_column(String(20), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    facteurs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    calcule_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class PlayerStat(Base):
    __tablename__ = "player_stat"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    player_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("player.id"), nullable=False
    )
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("match.id"), nullable=False
    )
    titulaire_confirme: Mapped[bool] = mapped_column(Boolean, default=False)
    buts_5_derniers: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    passes_5_dernieres: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)


class Coupon(Base):
    __tablename__ = "coupon"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    utilisateur_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    bookmaker_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("bookmaker_profile.id"), nullable=False
    )
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    profil_risque: Mapped[str] = mapped_column(String(50), nullable=False)
    cote_combinee: Mapped[float] = mapped_column(Float, nullable=False)
    probabilite_combinee: Mapped[float] = mapped_column(Float, nullable=False)
    value_coupon: Mapped[float] = mapped_column(Float, nullable=False)


class CouponSelection(Base):
    __tablename__ = "coupon_selection"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    coupon_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("coupon.id"), nullable=False
    )
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("match.id"), nullable=False
    )
    marche: Mapped[str] = mapped_column(String(50), nullable=False)
    selection: Mapped[str] = mapped_column(String(255), nullable=False)
    cote: Mapped[float] = mapped_column(Float, nullable=False)
    probabilite: Mapped[float] = mapped_column(Float, nullable=False)
