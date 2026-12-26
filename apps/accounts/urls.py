from django.urls import path

from . import views

urlpatterns = [
    path("2fa/setup/", views.setup_2fa, name="accounts_2fa_setup"),
    path("2fa/verify/", views.verify_2fa, name="accounts_2fa_verify"),
    path("2fa/recovery/", views.recovery_codes_once, name="accounts_2fa_recovery"),
    path("account/", views.my_account, name="accounts_my_account"),
    path("account/device/", views.change_device, name="accounts_change_device"),
    path("account/recovery-codes/", views.regenerate_recovery_codes, name="accounts_regenerate_recovery"),
    path("password_change/", views.AdminPasswordChangeView.as_view(), name="accounts_password_change"),
]
