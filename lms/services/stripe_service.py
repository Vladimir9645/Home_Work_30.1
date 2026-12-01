import stripe
from django.conf import settings

stripe.api_key = settings.STRIPE_API_KEY


def create_stripe_product(course) -> str:
    product = stripe.Product.create(
        name=course.title,
        description=course.description or '',
    )
    return product.id


def create_stripe_price(product_id: str, amount) -> str:
    price = stripe.Price.create(
        product=product_id,
        currency='rub',
        unit_amount=int(amount * 100),
    )
    return price.id


def create_stripe_session(price_id: str) -> dict:
    session = stripe.checkout.Session.create(
        success_url='http://127.0.0.1:8000/',
        cancel_url='http://127.0.0.1:8000/',
        line_items=[{'price': price_id, 'quantity': 1}],
        mode='payment',
    )
    return {'session_id': session.id, 'url': session.url}


def retrieve_session(session_id: str) -> dict:
    session = stripe.checkout.Session.retrieve(session_id)
    return {'payment_status': session.payment_status, 'status': session.status}
