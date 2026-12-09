"""URL routes for admin authentication and profile management."""

from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.AdminLoginView.as_view(), name="login"),
    path("logout/", views.AdminLogoutView.as_view(), name="logout"),
    path("profile/", views.AdminProfileView.as_view(), name="profile"),
    path("password/", views.AdminPasswordChangeView.as_view(), name="password_change"),
    path("customer/register/", views.CustomerRegisterView.as_view(), name="customer_register"),
    path("customer/login/", views.CustomerLoginView.as_view(), name="customer_login"),
    path(
        "customer/delete-data/",
        views.CustomerDataDeleteView.as_view(),
        name="customer_delete_data",
    ),
]
