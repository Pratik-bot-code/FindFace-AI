"""Views for admin login, logout, profile, and password updates."""

import logging

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import CreateView, UpdateView

from apps.core.audit import log_audit_event
from apps.core.models import AuditLog
from apps.core.storage import delete_private_file

from .forms import (
    AdminLoginForm,
    AdminPasswordChangeForm,
    AdminProfileForm,
    CustomerLoginForm,
    CustomerRegistrationForm,
)
from .mixins import EventAdminRequiredMixin
from .models import User

logger = logging.getLogger("apps.accounts")


class AdminLoginView(LoginView):
    """Admin authentication view."""

    template_name = "accounts/login.html"
    authentication_form = AdminLoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        user = form.get_user()
        logger.info("Admin login succeeded for username=%s", user.username)
        messages.success(self.request, f"Welcome back, {user.get_short_name() or user.username}.")
        return super().form_valid(form)

    def form_invalid(self, form):
        logger.warning(
            "Admin login failed for username=%s",
            self.request.POST.get("username", "<empty>"),
        )
        return super().form_invalid(form)


class AdminLogoutView(LogoutView):
    """Log out the current administrator (POST only)."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            logger.info("Admin logout for username=%s", request.user.username)
            messages.info(request, "You have been signed out.")
        return super().dispatch(request, *args, **kwargs)


class AdminProfileView(EventAdminRequiredMixin, UpdateView):
    """Update logged-in administrator's profile details."""

    model = User
    form_class = AdminProfileForm
    template_name = "accounts/profile.html"
    success_url = reverse_lazy("accounts:profile")

    def get_object(self, queryset=None):
        return self.request.user

    def form_valid(self, form):
        messages.success(self.request, "Profile updated successfully.")
        return super().form_valid(form)


class AdminPasswordChangeView(EventAdminRequiredMixin, PasswordChangeView):
    """Allow an administrator to rotate their password."""

    form_class = AdminPasswordChangeForm
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("accounts:profile")

    def form_valid(self, form):
        logger.info("Password changed for username=%s", self.request.user.username)
        messages.success(self.request, "Your password has been updated.")
        return super().form_valid(form)


class CustomerRegisterView(CreateView):
    """Allow attendees/customers to register an account for face search & downloads."""

    model = User
    form_class = CustomerRegistrationForm
    template_name = "accounts/customer_register.html"
    success_url = reverse_lazy("search:customer_dashboard")

    def form_valid(self, form):
        response = super().form_valid(form)
        login(self.request, self.object)
        log_audit_event(
            self.request,
            AuditLog.Action.AUTH_EVENT,
            target_type="User",
            target_id=str(self.object.id),
            metadata={"event": "customer_registered"},
            actor=self.object,
        )
        messages.success(self.request, "Account created! You can now search authorized events.")
        return response


class CustomerLoginView(LoginView):
    """Customer sign-in view redirecting to the customer dashboard."""

    template_name = "accounts/customer_login.html"
    authentication_form = CustomerLoginForm
    redirect_authenticated_user = True

    def get_success_url(self):
        return self.get_redirect_url() or str(reverse_lazy("search:customer_dashboard"))

    def form_valid(self, form):
        user = form.get_user()
        log_audit_event(
            self.request,
            AuditLog.Action.AUTH_EVENT,
            target_type="User",
            target_id=str(user.id),
            metadata={"event": "customer_login"},
            actor=user,
        )
        return super().form_valid(form)


class CustomerDataDeleteView(LoginRequiredMixin, View):
    """Allow an authenticated customer to delete all their search history & temporary selfies."""

    template_name = "accounts/customer_delete_data.html"

    def get(self, request):
        from apps.search.models import FaceSearchRequest

        search_count = FaceSearchRequest.objects.filter(user=request.user).count()
        return render(request, self.template_name, {"search_count": search_count})

    def post(self, request):
        from apps.search.models import FaceSearchRequest

        searches = list(FaceSearchRequest.objects.filter(user=request.user))
        deleted_count = len(searches)
        with transaction.atomic():
            for search_req in searches:
                if search_req.temp_selfie_key:
                    delete_private_file(search_req.temp_selfie_key)
            FaceSearchRequest.objects.filter(user=request.user).delete()

        delete_account = request.POST.get("delete_account") == "1"
        user_id = str(request.user.id)
        log_audit_event(
            request,
            AuditLog.Action.DATA_DELETION,
            target_type="User",
            target_id=user_id,
            metadata={
                "deleted_searches": deleted_count,
                "account_deactivated": delete_account,
            },
        )
        if delete_account and not request.user.is_event_admin:
            user = request.user
            logout(request)
            user.is_active = False
            user.save(update_fields=["is_active"])
            messages.info(
                request,
                "Your search history, temporary selfies, and customer account have been removed.",
            )
            return redirect("core:home")

        messages.success(
            request,
            f"Deleted {deleted_count} face search record(s) and any temporary selfies.",
        )
        return redirect("search:customer_dashboard")
