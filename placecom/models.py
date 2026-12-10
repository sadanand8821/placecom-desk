from typing import Literal, Optional

from pydantic import BaseModel, Field

FunctionArea = Literal[
    "Product Management", "Growth & Marketing", "Technology & Engineering",
    "Consulting & Strategy", "Finance", "Operations", "Entrepreneurship",
    "Human Resources", "Sales & Business Development", "Other",
]


class Role(BaseModel):
    company: str
    title: str
    start: str = Field(description="YYYY-MM, or YYYY if the month is absent")
    end: Optional[str] = Field(default=None, description="YYYY-MM, or null if current")
    is_current: bool = False
    highlights: list[str] = []


class Skill(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    category: Literal["functional", "technical", "leadership", "domain", "tool"]
    evidence: str = Field(description="A short phrase copied word-for-word from the document")


class Education(BaseModel):
    qualification: str
    institution: str
    start_year: Optional[int] = Field(default=None, ge=1990, le=2100)
    end_year: Optional[int] = Field(default=None, ge=1990, le=2100)
    in_progress: bool = False


class Profile(BaseModel):
    full_name: str
    headline: str = Field(description="One sentence on who this person is professionally")
    total_experience_months: int = Field(ge=0, le=600)
    primary_function: FunctionArea
    secondary_functions: list[FunctionArea] = []
    industries: list[str] = []
    roles: list[Role] = []
    skills: list[Skill] = []
    education: list[Education] = []
    achievements: list[str] = []
    career_goal: Optional[str] = Field(default=None, description="What the person says they want to do next, in one sentence, or null if the documents don't say")
    target_roles: list[str] = []


class Conflict(BaseModel):
    field: str
    resume_says: str
    onepager_says: str
    note: str = Field(description="Why this matters and what to check")


class TargetRole(BaseModel):
    title: str = Field(description="A specific job title, as it appears in postings")
    why: str = Field(max_length=250, description="Which parts of this background support it, and the honest gap")
    readiness: Literal["ready_now", "stretch", "after_mba"]
    move: Literal["step_up", "function_pivot", "domain_pivot"] = Field(
        default="function_pivot",
        description="step_up: same function, bigger scope; function_pivot: new function using their domain; domain_pivot: their function in a new industry")


class RoleSuggestions(BaseModel):
    roles: list[TargetRole] = Field(min_length=5, max_length=8)


class ConflictReport(BaseModel):
    conflicts: list[Conflict] = Field(
        description="Every disagreement found. Empty only if the documents fully agree.")
    checked: list[str] = Field(
        min_length=4, description="The specific facts compared, whether or not they disagreed")


class ProfileResult(BaseModel):
    profile: Profile
    conflicts: list[Conflict] = []