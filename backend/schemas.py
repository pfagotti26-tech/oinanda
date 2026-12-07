from typing import Literal, Optional
from pydantic import BaseModel, EmailStr, Field
from niches import ORDER

Segment = Literal[tuple(ORDER)]
class Signup(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)
    company: str = Field(min_length=2, max_length=80)
    segment: Segment = 'outro'
    phone: str = Field(default='', max_length=30)
    wa_optin: bool = True  # avisos da conta e dicas pelo WhatsApp (caixa já marcada no cadastro; desliga quando quiser)
    team: Literal['1', '2-4', '5-10', '11+', ''] = ''  # quantas pessoas atendem (ajuda a sugerir o plano)
    acq: Optional['Acq'] = None
class Acq(BaseModel):
    """De onde veio o cadastro: UTM do anúncio e a página do site por onde entrou."""
    source: str = Field(default='', max_length=80)
    medium: str = Field(default='', max_length=80)
    campaign: str = Field(default='', max_length=120)
    content: str = Field(default='', max_length=120)
    term: str = Field(default='', max_length=120)
    lp: str = Field(default='', max_length=80)        # página do site (ex.: clinicas)
    ref: str = Field(default='', max_length=200)      # site que mandou a pessoa
    gclid: str = Field(default='', max_length=200)
    fbclid: str = Field(default='', max_length=300)
    ga: str = Field(default='', max_length=40)        # identificador do Google Analytics (só vem do site quando a pessoa aceitou os cookies); não é guardado
Signup.model_rebuild()
class Login(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)
    code: Optional[str] = Field(default=None, max_length=20)  # código do autenticador (admin)
class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)
class Invite(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: EmailStr
    role: Literal['manager', 'agent'] = 'agent'
class MemberUpdate(BaseModel):
    role: Optional[Literal['manager', 'agent']] = None
    active: Optional[bool] = None
class CompanyUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=80)
    segment: Optional[Segment] = None
    phone: Optional[str] = Field(default=None, max_length=30)
    timezone: Optional[str] = Field(default=None, max_length=50)
class AdminCompanyUpdate(BaseModel):
    status: Optional[Literal['active', 'suspended']] = None
    plan: Optional[Literal['trial', 'oferta', 'completo', 'rede', 'essencial', 'profissional', 'equipe', 'oinanda']] = None
    extend_trial_days: Optional[int] = Field(default=None, ge=1, le=60)
    note: Optional[str] = Field(default=None, max_length=500)
