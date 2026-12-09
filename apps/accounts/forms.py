"""Forms for admin authentication and profile management."""

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, UserCreationForm

from .models import User


class AdminLoginForm(AuthenticationForm):
    """Bootstrap-styled authentication form enforcing event admin access."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {
                "class": "form-control form-control-lg",
                "placeholder": "Enter admin username",
                "autocomplete": "username",
            }
        )
        self.fields["password"].widget.attrs.update(
            {
                "class": "form-control form-control-lg",
                "placeholder": "Enter password",
                "autocomplete": "current-password",
            }
        )

    def confirm_login_allowed(self, user: User) -> None:
        super().confirm_login_allowed(user)
        if not user.is_event_admin:
            raise forms.ValidationError(
                "This account does not have administrator privileges.",
                code="not_admin",
            )


class AdminProfileForm(forms.ModelForm):
    """Form allowing administrators to update their profile metadata."""

    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "organization")
        widgets = {
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "organization": forms.TextInput(attrs={"class": "form-control"}),
        }


class AdminPasswordChangeForm(PasswordChangeForm):
    """Bootstrap-styled password change form."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({"class": "form-control"})


class CustomerRegistrationForm(UserCreationForm):
    """Registration form creating ATTENDEE accounts for customers."""

    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(
            attrs={"class": "form-control", "placeholder": "you@example.com"}
        ),
    )

    class Meta:
        model = User
        fields = ("username", "email", "first_name", "last_name")
        widgets = {
            "username": forms.TextInput(attrs={"class": "form-control"}),
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].widget.attrs.update({"class": "form-control"})
        self.fields["password2"].widget.attrs.update({"class": "form-control"})

    def save(self, commit: bool = True) -> User:
        user = super().save(commit=False)
        user.role = User.Role.ATTENDEE
        user.is_staff = False
        user.is_superuser = False
        if commit:
            user.save()
        return user


class CustomerLoginForm(AuthenticationForm):
    """Bootstrap-styled login form for event customers/attendees."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {
                "class": "form-control form-control-lg",
                "placeholder": "Enter your username",
                "autocomplete": "username",
            }
        )
        self.fields["password"].widget.attrs.update(
            {
                "class": "form-control form-control-lg",
                "placeholder": "Enter password",
                "autocomplete": "current-password",
            }
        )
