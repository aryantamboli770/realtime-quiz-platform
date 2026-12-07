"""Quiz and question validation models."""

from pydantic import BaseModel, Field, field_validator, model_validator


class QuizQuestion(BaseModel):
    """Single multiple-choice quiz question."""

    text: str = Field(..., min_length=1, max_length=300)
    options: list[str] = Field(..., min_length=2, max_length=6)
    correct_index: int = Field(..., ge=0, le=5)
    time_limit_sec: int = Field(..., ge=5, le=120)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Question text cannot be blank")
        if len(cleaned) > 300:
            raise ValueError("Question text must be at most 300 characters")
        return cleaned

    @field_validator("options")
    @classmethod
    def validate_options(cls, values: list[str]) -> list[str]:
        if not (2 <= len(values) <= 6):
            raise ValueError("Each question must have between 2 and 6 options")
        cleaned: list[str] = []
        for idx, option in enumerate(values):
            item = option.strip()
            if not item:
                raise ValueError(f"Option {idx} cannot be blank")
            if len(item) > 120:
                raise ValueError(f"Option {idx} must be at most 120 characters")
            cleaned.append(item)
        return cleaned

    @model_validator(mode="after")
    def validate_correct_index(self) -> "QuizQuestion":
        if not (0 <= self.correct_index < len(self.options)):
            raise ValueError("correct_index must reference one of the provided options")
        return self


class QuizCreate(BaseModel):
    """Quiz payload submitted by the host when creating a room."""

    title: str = Field(..., min_length=1, max_length=120)
    questions: list[QuizQuestion] = Field(..., min_length=1, max_length=50)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Quiz title cannot be blank")
        if len(cleaned) > 120:
            raise ValueError("Quiz title must be at most 120 characters")
        return cleaned
