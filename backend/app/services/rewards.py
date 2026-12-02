import os
import uuid
import secrets
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from datetime import datetime, timezone, timedelta
from app.models.users import User
from app.models.rewards import RewardTransaction, MarketplaceItem, RedemptionTransaction, PayoutRequest, OrgPaymentRequest
import traceback

REWARD_MIN_INTERVAL_HOURS = int(os.getenv("REWARD_MIN_INTERVAL_HOURS", "24"))

# Caps how many distinct accounts sharing the same device can collect the
# plant-registration bonus — without this, one device could farm unlimited
# free GXC by registering many throwaway accounts. Registration itself is
# never blocked, only the bonus; a shared household device that legitimately
# has a few real accounts is unaffected.
MAX_REWARDED_ACCOUNTS_PER_DEVICE = int(os.getenv("MAX_REWARDED_ACCOUNTS_PER_DEVICE", "3"))


async def get_user_balance(db: AsyncSession, user_id: uuid.UUID) -> int:
    """
    Authoritative current balance, computed as SUM(points) over the append-only
    ledger rather than trusting the most recent row's `balance_snapshot`. The
    snapshot column is kept for historical/audit display, but as a "trust the
    last write" value a single bad snapshot (a race, a bug, a bad migration)
    would corrupt every balance computed from it forever after. SUM is
    self-healing: it always reflects the actual transaction history.
    """
    result = await db.execute(
        select(func.coalesce(func.sum(RewardTransaction.points), 0))
        .filter(RewardTransaction.user_id == user_id)
    )
    return int(result.scalar_one())


async def credit_plant_registration_reward(db, user_id, plant_id, points=50) -> bool:
    """Legacy callers cannot issue unreviewed credits. Use review_submission."""
    return False


async def credit_growth_update_reward(db, user_id, plant_id) -> bool:
    """Legacy worker retries cannot issue credits without reviewed evidence."""
    return False


async def seed_default_marketplace_items(db: AsyncSession):
    """Seed default marketplace items if table is empty."""
    res = await db.execute(select(MarketplaceItem))
    items = res.scalars().all()
    if not items:
        default_items = [
            MarketplaceItem(
                title="Tree Planter Certificate & Badge",
                description="Digital verified NFT certificate for planting 5 native urban trees.",
                points_cost=30,
                category="Eco Badge",
                stock=500
            ),
            MarketplaceItem(
                title="$10 Botanical Nursery Voucher",
                description="Redeemable at partner organic nurseries for seeds and saplings.",
                points_cost=50,
                category="Eco Voucher",
                stock=100
            ),
            MarketplaceItem(
                title="Smart Soil Moisture Sensor Coupon",
                description="50% discount coupon for GreenXchange IoT soil monitoring sensors.",
                points_cost=75,
                category="Hardware",
                stock=50
            ),
            MarketplaceItem(
                title="Community Solar Carbon Offset Token",
                description="Offset 100kg CO2 via localized community solar energy projects.",
                points_cost=100,
                category="Carbon Offset",
                stock=200
            )
        ]
        db.add_all(default_items)
        await db.commit()


async def redeem_marketplace_item(db: AsyncSession, user_id: uuid.UUID, item_id: uuid.UUID) -> dict:
    """
    Redeems a marketplace item using GXC balance.
    Locks user and item rows to prevent race conditions.
    """
    try:
        # 1. Lock user
        user_res = await db.execute(select(User).filter(User.id == user_id).with_for_update())
        user = user_res.scalar_one_or_none()
        if not user:
            raise ValueError("User not found")

        # 2. Lock marketplace item
        item_res = await db.execute(select(MarketplaceItem).filter(MarketplaceItem.id == item_id).with_for_update())
        item = item_res.scalar_one_or_none()
        if not item or not item.is_active:
            raise ValueError("Item not available")
        if item.stock <= 0:
            raise ValueError("Item is out of stock")

        # 3. Check current balance
        current_balance = await get_user_balance(db, user_id)

        if current_balance < item.points_cost:
            raise ValueError(f"Insufficient GXC balance. You have {current_balance} pts, item requires {item.points_cost} pts.")

        # 4. Deduct stock & calculate new balance
        item.stock -= 1
        new_balance = current_balance - item.points_cost

        # 5. Insert negative transaction
        tx = RewardTransaction(
            user_id=user_id,
            points=-item.points_cost,
            trigger_event=f"MARKETPLACE_REDEEM_{item.title[:20].upper()}",
            balance_snapshot=new_balance
        )
        db.add(tx)

        # 6. Generate voucher code & create redemption record
        voucher = f"GXC-ECO-{secrets.token_hex(4).upper()}"
        redemption = RedemptionTransaction(
            user_id=user_id,
            item_id=item_id,
            points_spent=item.points_cost,
            voucher_code=voucher,
            status="CLAIMED"
        )
        db.add(redemption)

        await db.commit()
        await db.refresh(redemption)

        return {
            "success": True,
            "voucher_code": voucher,
            "new_balance": new_balance,
            "item_title": item.title,
            "redemption_id": str(redemption.id)
        }

    except Exception as e:
        await db.rollback()
        raise e


async def request_wallet_payout(db: AsyncSession, user_id: uuid.UUID, amount_gxc: int, wallet_address: str) -> PayoutRequest:
    """
    Submits a GXC token payout request to an external crypto wallet.
    Requires minimum threshold of 50 GXC and locks balance.
    """
    if amount_gxc < 50:
        raise ValueError("Minimum payout threshold is 50 GXC")

    if not wallet_address or not (wallet_address.startswith("0x") and len(wallet_address) == 42):
        raise ValueError("Invalid Web3 Ethereum/Polygon wallet address format (0x...)")

    try:
        # 1. Lock user
        user_res = await db.execute(select(User).filter(User.id == user_id).with_for_update())
        user = user_res.scalar_one_or_none()
        if not user:
            raise ValueError("User not found")

        # 2. Check balance
        current_balance = await get_user_balance(db, user_id)

        if current_balance < amount_gxc:
            raise ValueError(f"Insufficient GXC balance. Available: {current_balance} GXC, requested: {amount_gxc} GXC.")

        # 3. Calculate new balance & add append-only transaction
        new_balance = current_balance - amount_gxc
        tx = RewardTransaction(
            user_id=user_id,
            points=-amount_gxc,
            trigger_event="CRYPTO_WALLET_PAYOUT_PENDING",
            balance_snapshot=new_balance
        )
        db.add(tx)

        # 4. Create payout request
        payout = PayoutRequest(
            user_id=user_id,
            amount_gxc=amount_gxc,
            wallet_address=wallet_address,
            status="PENDING"
        )
        db.add(payout)

        await db.commit()
        await db.refresh(payout)
        return payout

    except Exception as e:
        await db.rollback()
        raise e


async def create_org_payment_request(
    db: AsyncSession,
    org_id: uuid.UUID,
    user_identifier: str,
    amount_gxc: int,
    service_description: str
) -> OrgPaymentRequest:
    """
    Organization issues a GXC payment request for an eco-service to a target user.
    """
    if amount_gxc <= 0:
        raise ValueError("Requested GXC payment amount must be greater than 0")

    # Only organization accounts may issue payment requests — without this check
    # any authenticated citizen could impersonate an "organization" (using their
    # own display name) and solicit GXC payments from other users.
    org_res = await db.execute(select(User).filter(User.id == org_id))
    org_user = org_res.scalars().first()
    if not org_user or not (getattr(org_user, "is_org", False) or getattr(org_user, "role", None) == "ORGANIZATION"):
        raise ValueError("Only authorized organization accounts can issue payment requests")

    # Resolve target user by UUID or Email (emails are stored in lower case)
    user_identifier = user_identifier.strip()
    email_key = user_identifier.lower()
    query = select(User)
    try:
        user_uuid = uuid.UUID(user_identifier)
        query = query.filter((User.id == user_uuid) | (User.email == email_key))
    except ValueError:
        query = query.filter(User.email == email_key)

    user_res = await db.execute(query)
    target_user = user_res.scalars().first()

    if not target_user:
        raise ValueError(f"Target user '{user_identifier}' not found")

    if target_user.id == org_id:
        raise ValueError("Cannot issue a payment request to yourself")

    req = OrgPaymentRequest(
        org_id=org_id,
        user_id=target_user.id,
        amount_gxc=amount_gxc,
        service_description=service_description,
        status="PENDING"
    )
    db.add(req)
    await db.commit()
    await db.refresh(req)

    org_name = org_user.name if org_user else "Partner Organization"

    # Dispatch email notification to target citizen directly. Not routed through
    # Celery: task.delay() only raises if the Redis broker itself is unreachable —
    # if Redis is up but no worker process is consuming the queue (a worker is a
    # separate process; see the `worker` service in docker-compose.yml), the task
    # is queued successfully, no exception is ever raised, and the email silently
    # never gets sent. A direct await here guarantees an actual send attempt, same
    # as the verification/password-reset emails elsewhere in this codebase.
    # The request is already saved. If the email cannot be sent, keep the request
    # (the citizen still sees it in the Rewards Hub) instead of failing the call,
    # which would invite the organization to retry and create duplicates.
    from app.services.email import send_org_payment_request_email
    try:
        await send_org_payment_request_email(
            target_user.email,
            target_user.name,
            org_name,
            float(amount_gxc),
            service_description
        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Payment request %s saved but notification email failed", req.id)

    return req


async def approve_org_payment_request(
    db: AsyncSession,
    user_id: uuid.UUID,
    request_id: uuid.UUID,
    password: str
) -> dict:
    """
    User approves a pending organization payment request by confirming password.
    Deducts GXC from user via append-only ledger and credits organization.
    """
    from app.core.security import verify_password
    from datetime import datetime, timezone

    try:
        # 1. Lock user and verify password
        user_res = await db.execute(select(User).filter(User.id == user_id).with_for_update())
        user = user_res.scalar_one_or_none()
        if not user:
            raise ValueError("User not found")

        if not verify_password(password, user.password_hash):
            raise ValueError("Incorrect password authentication. Payment approval rejected.")

        # 2. Fetch pending request
        req_res = await db.execute(
            select(OrgPaymentRequest).filter(
                OrgPaymentRequest.id == request_id,
                OrgPaymentRequest.user_id == user_id,
                OrgPaymentRequest.status == "PENDING"
            ).with_for_update()
        )
        req = req_res.scalar_one_or_none()
        if not req:
            raise ValueError("Pending payment request not found or already processed")

        # 3. Check user balance
        user_bal = await get_user_balance(db, user_id)
        if user_bal < req.amount_gxc:
            raise ValueError(f"Insufficient GXC balance. Available: {user_bal} GXC, Required: {req.amount_gxc} GXC.")

        # 4. Deduct GXC from User via append-only transaction
        new_user_bal = user_bal - req.amount_gxc
        user_tx = RewardTransaction(
            user_id=user_id,
            points=-req.amount_gxc,
            trigger_event="ORG_SERVICE_PAYMENT",
            balance_snapshot=new_user_bal
        )
        db.add(user_tx)

        # 5. Lock Org & Credit Org account via append-only transaction
        org_res = await db.execute(select(User).filter(User.id == req.org_id).with_for_update())
        org_user = org_res.scalar_one_or_none()
        if org_user:
            org_bal = await get_user_balance(db, req.org_id)
            new_org_bal = org_bal + req.amount_gxc
            org_tx = RewardTransaction(
                user_id=req.org_id,
                points=req.amount_gxc,
                trigger_event="SERVICE_PAYMENT_RECEIVED",
                balance_snapshot=new_org_bal
            )
            db.add(org_tx)

        # 6. Update request status
        req.status = "APPROVED"
        req.processed_at = datetime.now(timezone.utc)

        await db.commit()

        return {
            "success": True,
            "new_balance": new_user_bal,
            "amount_paid": req.amount_gxc,
            "service_description": req.service_description,
            "request_id": str(req.id)
        }

    except Exception as e:
        await db.rollback()
        raise e


async def reject_org_payment_request(
    db: AsyncSession,
    user_id: uuid.UUID,
    request_id: uuid.UUID
) -> dict:
    """
    User rejects a pending organization payment request.
    """
    from datetime import datetime, timezone

    req_res = await db.execute(
        select(OrgPaymentRequest).filter(
            OrgPaymentRequest.id == request_id,
            OrgPaymentRequest.user_id == user_id,
            OrgPaymentRequest.status == "PENDING"
        )
    )
    req = req_res.scalar_one_or_none()
    if not req:
        raise ValueError("Pending payment request not found or already processed")

    req.status = "REJECTED"
    req.processed_at = datetime.now(timezone.utc)
    await db.commit()
    return {"success": True, "request_id": str(req.id), "status": "REJECTED"}


