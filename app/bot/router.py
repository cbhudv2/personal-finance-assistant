from aiogram import Dispatcher, Router

from app.bot.controller import TelegramController
from app.bot.middleware import AuthorizationMiddleware


def create_dispatcher(controller: TelegramController) -> Dispatcher:
    dispatcher = Dispatcher(disable_fsm=True)
    dispatcher.update.outer_middleware(AuthorizationMiddleware(controller.chat_id))
    router = Router(name="finance")
    router.message.register(controller.handle_message)
    router.callback_query.register(controller.handle_callback)
    dispatcher.include_router(router)
    return dispatcher
