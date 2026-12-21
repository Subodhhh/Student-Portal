from pydantic import BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    # Student logs in using an email and password.
    login: str = Field(min_length=1)
    password: str = Field(min_length=1)


class LoginResponse(BaseModel):
    message: str

class ForgotPasswordRequest(BaseModel):
    email: str

class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1)
    new_password: str = Field(min_length=8)
    accept_privacy: bool = False



class EmailChangeRequest(BaseModel):
    new_email: EmailStr
    current_password: str = Field(min_length=1, max_length=256)


class EmailChangeConfirm(BaseModel):
    token: str = Field(min_length=1)
