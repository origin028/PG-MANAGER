from app.db.base import Base
from app.models.role import Role
from app.models.property import Company, Property
from app.models.user import User, UserPropertyAccess, RefreshToken
from app.models.room import Room
from app.models.bed import Bed
from app.models.resident import Resident
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.models.complaint import Complaint
from app.models.expense import Expense
from app.models.staff import Staff
from app.models.lead import Lead
from app.models.notice import Notice
from app.models.audit_log import AuditLog
from app.models.notification import Notification
from app.models.device_token import DeviceToken
from app.models.receipt import Receipt
from app.models.webhook_event import ProcessedWebhookEvent
from app.models.payment_link import PaymentLink
from app.models.payment_reservation import PaymentReservation
from app.models.otp_verification import OTPVerification
from app.models.pending_registration import PendingResidentRegistration
from app.models.stored_upload import StoredUpload
from app.models.food_menu import FoodMenu
from app.models.resident_preference import ResidentPreference
from app.models.announcement import Announcement
from app.models.deposit_ledger import DepositLedgerEntry
from app.models.attendance import AttendanceDeviceKey, AttendanceLog
from app.models.meal_serving import MealServing
from app.models.license_activation import LicenseActivation

__all__ = [
    "Base",
    "Company",
    "Role",
    "Property",
    "User",
    "UserPropertyAccess",
    "RefreshToken",
    "Room",
    "Bed",
    "Resident",
    "Invoice",
    "Payment",
    "Complaint",
    "Expense",
    "Staff",
    "Lead",
    "Notice",
    "Announcement",
    "AuditLog",
    "Notification",
    "DeviceToken",
    "Receipt",
    "ProcessedWebhookEvent",
    "PaymentLink",
    "PaymentReservation",
    "OTPVerification",
    "PendingResidentRegistration",
    "StoredUpload",
    "FoodMenu",
    "ResidentPreference",
    "LicenseActivation",
]
