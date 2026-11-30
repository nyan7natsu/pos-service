import asyncio
import datetime
from logging import getLogger
from typing import TYPE_CHECKING, Any, Literal, override

import nextcord
from aiohttp.web import Request, Response, json_response
from nextcord import SlashOption
from nextcord.ext import application_checks
from nextcord.types import interactions

from ..bot import BotApp
from ..lib.ledger import JST
from ..model import (CashCount, CashCountEvent, CloseEvent, DiscountData,
                     EventsSource, EventsType, OpenEvent, RefundEvent,
                     SaleEvent, VoidEvent)
from ..ui import RadioGroup
from ..webutil import WebCog, get, post

if TYPE_CHECKING:
    from .backstage import BackStage

_logger = getLogger(__name__)

class Register(WebCog):
    class MismatchModal(nextcord.ui.Modal):
        result: asyncio.Future[
            tuple[
                Literal["adjust", "ignore", "cancel"],
                nextcord.Interaction
            ]
        ]

        def __init__(
            self,
            bot: BotApp,
            idempotency_key: str,
            total: int,
            excepted_total: int,
            amount: CashCount,
            enable_adjust_button: bool = True,
            enable_ignore_button: bool = True,
        ):
            super().__init__(title="Cash Count Mismatch")
            self.bot = bot
            self.idempotency_key = idempotency_key
            self.total = total
            self.excepted_total = excepted_total
            self.amount: CashCount = amount
            self.result = asyncio.get_running_loop().create_future()

            options = []
            if enable_adjust_button:
                options.append(
                    {
                        "label": "Adjust register to match reported cash count",
                        "value": "adjust",
                    }
                )
            if enable_ignore_button:
                options.append(
                    {
                        "label": "Ignore mismatch and proceed with operation",
                        "value": "ignore",
                    }
                )
            options.append(
                {
                    "label": "Cancel operation",
                    "value": "cancel",
                }
            )

            self.radio_group = RadioGroup(
                options=options,
                custom_id="mismatch_radio",
                required=True,
            )
            self.radio_label = nextcord.components.Label(
                label="Choose an action:",
                description=f"Reported total cash ({self.total} yen) does not match expected total cash ({self.excepted_total} yen).",
                component=self.radio_group,
            )

        @override
        def to_dict(self) -> dict[str, Any]:
            return {
                "title": self.title,
                "custom_id": self.custom_id,
                "components": [
                    self.radio_label.to_dict(),
                ],
            }

        def get_component(
            self, data: interactions.InteractionData, custom_id: str
        ) -> interactions.ComponentInteractionData | None:
            return next(
                (
                    c
                    for c in data.get("components", [])
                    if c.get("component", {}).get("custom_id") == custom_id
                ),
                {},
            ).get("component", None)

        async def callback(self, interaction: nextcord.Interaction):
            assert isinstance(
                interaction.user,
                nextcord.User | nextcord.Member
            )
            assert interaction.data, "Interaction data is None"

            await interaction.response.defer(ephemeral=True, with_message=True)

            if self.result.done():
                await interaction.send(
                    "This modal has already been processed. Please wait for the operation to complete.",
                    ephemeral=True,
                )
                return

            comp = self.get_component(
                interaction.data, self.radio_group.custom_id)
            if comp is None:
                self.result.set_result(("cancel", interaction))
                return

            value: Literal[
                "adjust",
                "ignore",
                "cancel"
            ] = comp.get("value")  # type: ignore

            self.result.set_result((value, interaction))

    @get("/api/cash/threshold")
    async def handle_cash_threshold(self, request: Request) -> Response:
        "現在の現金在高の閾値を返すAPIエンドポイント"

        cog: "BackStage | None" = self.bot.get_cog("BackStage")  # type: ignore

        if not self.bot.app.authenticator.check_request(request) and not (cog and cog.is_session_valid(request)):
            return json_response({"error": "unauthorized"}, status=401)

        thresholds = self.bot.app.ledger.threshold

        return json_response(thresholds.model_dump(), status=200)

    @get("/api/cash/level")
    async def handle_cash_level(self, request: Request) -> Response:
        "現在の現金在高の状態を返すAPIエンドポイント"

        if not self.bot.app.authenticator.check_request(request):
            return json_response({"error": "unauthorized"}, status=401)

        cash_level = self.bot.app.ledger.check_cash_level(skip_report=True)

        return json_response(cash_level.model_dump(), status=200)

    @nextcord.slash_command(name="register", description="Register operations")
    async def slash_register(self, _: nextcord.Interaction): ...

    async def _open(
        self,
        cash_count: CashCount,
        operator: int,
        idempotency_key: str,
        occurred_at: datetime.datetime,
    ):
        return await self.bot.app.ledger.append(
            OpenEvent(
                idempotency_key=idempotency_key,
                type=EventsType.OPEN,
                source=EventsSource.DISCORD,
                cash_delta=cash_count.total() - self.bot.app.ledger.expected_cash(),
                discount=DiscountData(discount_price=0, ids=[]),
                operator=operator,
                occurred_at=occurred_at,
                cash_count=cash_count,
            )
        )

    @application_checks.guild_only()
    @slash_register.subcommand(name="open", description="Open the register")
    async def slash_open_register(
        self,
        interaction: nextcord.Interaction,
        yen_10000: int = SlashOption(
            name="yen_10000",
            description="Amount in 10,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_5000: int = SlashOption(
            name="yen_5000",
            description="Amount in 5,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_2000: int = SlashOption(
            name="yen_2000",
            description="Amount in 2,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_1000: int = SlashOption(
            name="yen_1000",
            description="Amount in 1,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_500: int = SlashOption(
            name="yen_500",
            description="Amount in 500 yen units",
            min_value=0,
            required=True,
        ),
        yen_100: int = SlashOption(
            name="yen_100",
            description="Amount in 100 yen units",
            min_value=0,
            required=True,
        ),
        yen_50: int = SlashOption(
            name="yen_50",
            description="Amount in 50 yen units",
            min_value=0,
            required=True,
        ),
        yen_10: int = SlashOption(
            name="yen_10",
            description="Amount in 10 yen units",
            min_value=0,
            required=True,
        ),
        yen_5: int = SlashOption(
            name="yen_5",
            description="Amount in 5 yen units",
            min_value=0,
            required=True,
        ),
        yen_1: int = SlashOption(
            name="yen_1",
            description="Amount in 1 yen units",
            min_value=0,
            required=True,
        ),
    ):
        if self.bot.app.ledger.is_open():
            await interaction.send(
                "Cannot open the register because it is already open :D",
                ephemeral=True,
            )
            return

        assert isinstance(interaction.user, nextcord.User | nextcord.Member)
        assert isinstance(interaction.channel, nextcord.TextChannel)

        cash_count = CashCount(
            yen_10000=yen_10000,
            yen_5000=yen_5000,
            yen_2000=yen_2000,
            yen_1000=yen_1000,
            yen_500=yen_500,
            yen_100=yen_100,
            yen_50=yen_50,
            yen_10=yen_10,
            yen_5=yen_5,
            yen_1=yen_1,
        )

        excepted_total = self.bot.app.ledger.expected_cash()
        total = cash_count.total()
        modal_sent = False
        sendable_interaction: nextcord.Interaction = interaction

        last_event_id = self.bot.app.ledger.last_id()

        if last_event_id != 0 and total != excepted_total:
            modal = self.MismatchModal(
                bot=self.bot,
                idempotency_key=str(interaction.id),
                total=total,
                excepted_total=excepted_total,
                amount=cash_count,
                enable_ignore_button=False,
            )
            await interaction.response.send_modal(modal)
            try:
                result = await asyncio.wait_for(modal.result, timeout=120)
            except asyncio.TimeoutError:
                modal.stop()
                raise asyncio.TimeoutError("Modal interaction timed out.")

            if result[0] == "cancel":
                await result[1].send(
                    "Operation canceled due to cash count mismatch.",
                    ephemeral=True,
                )
                return
            sendable_interaction = result[1]

            modal.stop()

            modal_sent = True

        if not modal_sent:
            await interaction.response.defer(ephemeral=True)

        if last_event_id != self.bot.app.ledger.last_id():
            await sendable_interaction.send(
                "The register state has changed since you started this operation. Please try again.",
                ephemeral=True,
            )
            return

        entries, wait = await self._open(
            cash_count=cash_count,
            operator=interaction.user.id,
            idempotency_key=str(interaction.id),
            occurred_at=interaction.created_at,
        )

        await wait

        embed = nextcord.Embed(
            title=f"#{entries[0].id} Register Opened",
            description=f"Reported cash count by {interaction.user.mention}. Total cash: {total} yen.\nExpected total cash: {excepted_total} yen.\nDifference: {total - excepted_total} yen.",
            color=nextcord.Color.blue(),
        ).set_footer(text=f"open|{interaction.id}|{self.bot.app.conf['lease_label']}")

        [
            embed.add_field(
                name=f"{name.split('_')[1]} yen",
                value=f"{getattr(cash_count, name)} {'bill(s)' if name in ('yen_1000', 'yen_5000', 'yen_10000') else 'coin(s)'}",
                inline=True,
            )
            for name in CashCount.model_fields.keys()
        ]

        await sendable_interaction.send(
            "Successfully opened the register and reported cash count.",
            embed=embed,
            ephemeral=True,
        )

        self.bot.create_report_task("", embed)

    @post("/api/backstage/open")
    async def handle_open(self, request: Request) -> Response:
        "レジ開設処理を行うAPIエンドポイント。開設処理の結果として開設イベントのIDを返す。再送の場合は前回の結果を返す。"

        cog: "BackStage | None" = self.bot.get_cog("BackStage")  # type: ignore
        if cog is None:
            return json_response({"error": "backstage not loaded"}, status=500)

        if not cog.is_session_valid(request):
            return json_response({"error": "unauthorized"}, status=401)

        try:
            data = await request.json()
            cash_count_data = data["cash_count"]
            cash_count = CashCount(**cash_count_data)
            operator = cog.get_session_data(request)
            if operator is None:
                return json_response({"error": "unauthorized"}, status=401)
            idempotency_key = data["idempotency_key"]
            occurred_at = datetime.datetime.now(tz=JST)
            ignore_mismatch = data.get("ignore_mismatch", False)
        except Exception as e:
            _logger.warning("Invalid open data: %s", e)
            return json_response({"error": "invalid request", "detail": str(e)}, status=422)

        existing = self.bot.app.ledger.find(idempotency_key=idempotency_key)
        if existing:
            await self.bot.app.ledger.wait_saved(ids=[existing.id])
            return cog.update_expires(
                request.cookies.get("backstage_session", ""),
                json_response({"event_id": existing.id}, status=200)
            )

        excepted_total = self.bot.app.ledger.expected_cash()
        total = cash_count.total()

        last_event_id = self.bot.app.ledger.last_id()

        if last_event_id != 0 and total != excepted_total and not ignore_mismatch:
            return cog.update_expires(
                request.cookies.get("backstage_session", ""),
                json_response(
                    {
                        "error": "cash_count_mismatch",
                        "detail": f"Reported total cash ({total} yen) does not match expected total cash ({excepted_total} yen). if you want to ignore this mismatch, set 'ignore_mismatch' to true.",
                        "expected": excepted_total,
                        "reported": total,
                        "diff": total - excepted_total,
                    },
                    status=422,
                )
            )

        if last_event_id != self.bot.app.ledger.last_id():
            return cog.update_expires(
                request.cookies.get("backstage_session", ""),
                json_response(
                    {
                        "error": "register_state_changed",
                        "detail": "The register state has changed since you started this operation. Please try again.",
                    },
                    status=409,
                )
            )

        if self.bot.app.ledger.is_open():
            return cog.update_expires(
                request.cookies.get("backstage_session", ""),
                json_response({"error": "register already open"}, status=409)
            )

        entries, wait = await self._open(
            cash_count=cash_count,
            operator=operator[0],
            idempotency_key=idempotency_key,
            occurred_at=occurred_at,
        )

        await wait

        return cog.update_expires(
            request.cookies.get("backstage_session", ""),
            json_response({"event_id": entries[0].id}, status=200)
        )

    async def _report_x(
        self,
        cash_count: CashCount,
        source: EventsSource,
        operator: int,
        idempotency_key: str,
        occurred_at: datetime.datetime,
        cash_delta: int = 0
    ):
        return await self.bot.app.ledger.append(
            CashCountEvent(
                idempotency_key=idempotency_key,
                type=EventsType.X,
                source=source,
                cash_delta=cash_delta,
                discount=DiscountData(discount_price=0, ids=[]),
                operator=operator,
                occurred_at=occurred_at,
                cash_count=cash_count,
            )
        )

    @application_checks.guild_only()
    @slash_register.subcommand(name="x_report", description="Report operation X")
    async def slash_report_x(
        self,
        interaction: nextcord.Interaction,
        yen_10000: int = SlashOption(
            name="yen_10000",
            description="Amount in 10,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_5000: int = SlashOption(
            name="yen_5000",
            description="Amount in 5,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_2000: int = SlashOption(
            name="yen_2000",
            description="Amount in 2,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_1000: int = SlashOption(
            name="yen_1000",
            description="Amount in 1,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_500: int = SlashOption(
            name="yen_500",
            description="Amount in 500 yen units",
            min_value=0,
            required=True,
        ),
        yen_100: int = SlashOption(
            name="yen_100",
            description="Amount in 100 yen units",
            min_value=0,
            required=True,
        ),
        yen_50: int = SlashOption(
            name="yen_50",
            description="Amount in 50 yen units",
            min_value=0,
            required=True,
        ),
        yen_10: int = SlashOption(
            name="yen_10",
            description="Amount in 10 yen units",
            min_value=0,
            required=True,
        ),
        yen_5: int = SlashOption(
            name="yen_5",
            description="Amount in 5 yen units",
            min_value=0,
            required=True,
        ),
        yen_1: int = SlashOption(
            name="yen_1",
            description="Amount in 1 yen units",
            min_value=0,
            required=True,
        ),
    ):
        if not self.bot.app.ledger.is_open():
            await interaction.send(
                "Cannot report cash count because the register is closed.",
                ephemeral=True,
            )
            return

        assert isinstance(interaction.user, nextcord.User | nextcord.Member)
        assert isinstance(interaction.channel, nextcord.TextChannel)

        cash_count = CashCount(
            yen_10000=yen_10000,
            yen_5000=yen_5000,
            yen_2000=yen_2000,
            yen_1000=yen_1000,
            yen_500=yen_500,
            yen_100=yen_100,
            yen_50=yen_50,
            yen_10=yen_10,
            yen_5=yen_5,
            yen_1=yen_1,
        )

        excepted_total = self.bot.app.ledger.expected_cash()
        total = cash_count.total()
        modal_sent = False
        sendable_interaction: nextcord.Interaction = interaction

        last_event_id = self.bot.app.ledger.last_id()

        if total != excepted_total:
            modal = self.MismatchModal(
                bot=self.bot,
                idempotency_key=str(interaction.id),
                total=total,
                excepted_total=excepted_total,
                amount=cash_count,
                enable_adjust_button=False,
            )
            await interaction.response.send_modal(modal)
            try:
                result = await asyncio.wait_for(modal.result, timeout=120)
            except asyncio.TimeoutError:
                modal.stop()
                raise asyncio.TimeoutError("Modal interaction timed out.")

            if result[0] == "cancel":
                await result[1].send(
                    "Operation canceled due to cash count mismatch.",
                    ephemeral=True,
                )
                return
            sendable_interaction = result[1]

            modal.stop()

            modal_sent = True

        if not modal_sent:
            await interaction.response.defer(ephemeral=True)

        if last_event_id != self.bot.app.ledger.last_id():
            await sendable_interaction.send(
                "The register state has changed since you started this operation. Please try again.",
                ephemeral=True,
            )
            return

        entries, wait = await self._report_x(
            cash_count=cash_count,
            operator=interaction.user.id,
            source=EventsSource.DISCORD,
            idempotency_key=str(interaction.id),
            occurred_at=interaction.created_at,
            cash_delta=0
        )

        await wait

        embed = nextcord.Embed(
            title=f"#{entries[0].id} Cash Count Reported",
            description=f"Reported cash count by {interaction.user.mention}. Total cash: {total} yen.\nExpected total cash: {excepted_total} yen.\nDifference: {total - excepted_total} yen.",
            color=nextcord.Color.blue(),
        ).set_footer(
            text=f"x_report|{interaction.id}|{self.bot.app.conf['lease_label']}"
        )

        [
            embed.add_field(
                name=f"{name.split('_')[1]} yen",
                value=f"{getattr(cash_count, name)} {'bill(s)' if name in ('yen_1000', 'yen_5000', 'yen_10000') else 'coin(s)'}",
                inline=True,
            )
            for name in CashCount.model_fields.keys()
        ]

        await sendable_interaction.send(
            "Successfully reported cash count.",
            embed=embed,
            ephemeral=True,
        )

        self.bot.create_report_task("", embed)

    @post("/api/backstage/x_report")
    async def handle_x_report(self, request: Request) -> Response:
        "レジX報告処理を行うAPIエンドポイント。X報告処理の結果としてイベントのIDを返す。再送の場合は前回の結果を返す。"

        cog: "BackStage | None" = self.bot.get_cog("BackStage")  # type: ignore
        if cog is None:
            return json_response({"error": "backstage not loaded"}, status=500)

        if not cog.is_session_valid(request):
            return json_response({"error": "unauthorized"}, status=401)

        try:
            data = await request.json()
            cash_count_data = data["cash_count"]
            cash_count = CashCount(**cash_count_data)
            operator = cog.get_session_data(request)
            if operator is None:
                return json_response({"error": "unauthorized"}, status=401)
            idempotency_key = data["idempotency_key"]
            occurred_at = datetime.datetime.now(tz=JST)
            ignore_mismatch = data.get("ignore_mismatch", False)
        except Exception as e:
            _logger.warning("Invalid x_report data: %s", e)
            return json_response({"error": "invalid request", "detail": str(e)}, status=422)

        existing = self.bot.app.ledger.find(idempotency_key=idempotency_key)
        if existing:
            await self.bot.app.ledger.wait_saved(ids=[existing.id])
            return cog.update_expires(
                request.cookies.get("backstage_session", ""),
                json_response({"event_id": existing.id}, status=200)
            )

        if not self.bot.app.ledger.is_open():
            return cog.update_expires(
                request.cookies.get("backstage_session", ""),
                json_response({"error": "register closed"}, status=409)
            )

        expected_total = self.bot.app.ledger.expected_cash()
        total = cash_count.total()

        if total != expected_total and not ignore_mismatch:
            return cog.update_expires(
                request.cookies.get("backstage_session", ""),
                json_response(
                    {
                        "error": "cash_count_mismatch",
                        "detail": f"Reported total cash ({total} yen) does not match expected total cash ({expected_total} yen).",
                        "expected": expected_total,
                        "reported": total,
                        "diff": total - expected_total,
                    },
                    status=422,
                )
            )

        entries, wait = await self._report_x(
            cash_count=cash_count,
            operator=operator[0],
            source=EventsSource.BACKSTAGE,
            idempotency_key=idempotency_key,
            occurred_at=occurred_at,
            cash_delta=0
        )

        await wait

        return cog.update_expires(
            request.cookies.get("backstage_session", ""),
            json_response({
                "event_id": entries[0].id
            }, status=200)
        )

    @application_checks.guild_only()
    @slash_register.subcommand(name="close", description="Close the register")
    async def slash_close_register(
        self,
        interaction: nextcord.Interaction,
        yen_10000: int = SlashOption(
            name="yen_10000",
            description="Amount in 10,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_5000: int = SlashOption(
            name="yen_5000",
            description="Amount in 5,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_2000: int = SlashOption(
            name="yen_2000",
            description="Amount in 2,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_1000: int = SlashOption(
            name="yen_1000",
            description="Amount in 1,000 yen units",
            min_value=0,
            required=True,
        ),
        yen_500: int = SlashOption(
            name="yen_500",
            description="Amount in 500 yen units",
            min_value=0,
            required=True,
        ),
        yen_100: int = SlashOption(
            name="yen_100",
            description="Amount in 100 yen units",
            min_value=0,
            required=True,
        ),
        yen_50: int = SlashOption(
            name="yen_50",
            description="Amount in 50 yen units",
            min_value=0,
            required=True,
        ),
        yen_10: int = SlashOption(
            name="yen_10",
            description="Amount in 10 yen units",
            min_value=0,
            required=True,
        ),
        yen_5: int = SlashOption(
            name="yen_5",
            description="Amount in 5 yen units",
            min_value=0,
            required=True,
        ),
        yen_1: int = SlashOption(
            name="yen_1",
            description="Amount in 1 yen units",
            min_value=0,
            required=True,
        ),
    ):
        if not self.bot.app.ledger.is_open():
            await interaction.send(
                "Cannot report cash count because the register is closed.",
                ephemeral=True,
            )
            return

        assert isinstance(interaction.user, nextcord.User | nextcord.Member)
        assert isinstance(interaction.channel, nextcord.TextChannel)

        cash_count = CashCount(
            yen_10000=yen_10000,
            yen_5000=yen_5000,
            yen_2000=yen_2000,
            yen_1000=yen_1000,
            yen_500=yen_500,
            yen_100=yen_100,
            yen_50=yen_50,
            yen_10=yen_10,
            yen_5=yen_5,
            yen_1=yen_1,
        )

        excepted_total = self.bot.app.ledger.expected_cash()
        total = cash_count.total()
        modal_sent = False
        sendable_interaction: nextcord.Interaction = interaction

        last_event_id = self.bot.app.ledger.last_id()

        if total != excepted_total:
            modal = self.MismatchModal(
                bot=self.bot,
                idempotency_key=str(interaction.id),
                total=total,
                excepted_total=excepted_total,
                amount=cash_count,
                enable_ignore_button=False,
            )
            await interaction.response.send_modal(modal)
            try:
                result = await asyncio.wait_for(modal.result, timeout=120)
            except asyncio.TimeoutError:
                modal.stop()
                raise asyncio.TimeoutError("Modal interaction timed out.")

            if result[0] == "cancel":
                await result[1].send(
                    "Operation canceled due to cash count mismatch.",
                    ephemeral=True,
                )
                return
            sendable_interaction = result[1]

            modal.stop()

            modal_sent = True

        if not modal_sent:
            await interaction.response.defer(ephemeral=True)

        if last_event_id != self.bot.app.ledger.last_id():
            await sendable_interaction.send(
                "The register state has changed since you started this operation. Please try again.",
                ephemeral=True,
            )
            return

        entries, wait = await self.bot.app.ledger.append(
            CloseEvent(
                idempotency_key=str(interaction.id),
                type=EventsType.CLOSE,
                source=EventsSource.DISCORD,
                cash_delta=total - excepted_total,
                discount=DiscountData(discount_price=0, ids=[]),
                operator=interaction.user.id,
                occurred_at=interaction.created_at,
                cash_count=cash_count,
            ),
        )

        await wait

        embed = nextcord.Embed(
            title=f"#{entries[0].id} Register Closed",
            description=(
                f"Reported cash: {total} yen.\n"
                f"Expected cash: {excepted_total} yen. (Δ{total - excepted_total} yen)\n"
            ),
            color=nextcord.Color.blue(),
        ).set_footer(
            text=f"z_report|{interaction.id}|{self.bot.app.conf['lease_label']}"
        ).set_author(
            name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url
        )

        [
            embed.add_field(
                name=f"{name.split('_')[1]} yen",
                value=f"{getattr(cash_count, name)} {'bill(s)' if name in ('yen_1000', 'yen_5000', 'yen_10000') else 'coin(s)'}",
                inline=True,
            )
            for name in CashCount.model_fields.keys()
        ]

        await sendable_interaction.send(
            "Successfully reported cash count.",
            embed=embed,
            ephemeral=True,
        )

        self.bot.create_report_task("", embed)

    @get("/api/register/status")
    async def handle_register_status(self, request: Request) -> Response:
        "レジの状態を返すAPIエンドポイント。レジが開いているかどうかと，現在の現金残高を返す。"
        cog: "BackStage | None" = self.bot.get_cog("BackStage")  # type: ignore

        if not self.bot.app.authenticator.check_request(request) and (cog is None or not cog.is_session_valid(request)):
            return json_response({"error": "unauthorized"}, status=401)

        is_open = self.bot.app.ledger.is_open()
        cash_count = self.bot.app.ledger.get_cash_count()
        return json_response(
            {
                "is_open": is_open,
                "cash_count": cash_count.model_dump() if cash_count else None,
                "expected_cash": self.bot.app.ledger.expected_cash(),
                "last_event_id": self.bot.app.ledger.last_id(),
            }
        )

    @application_checks.guild_only()
    @slash_register.subcommand(name="log", description="Get register log")
    async def slash_register_log(
        self,
        interaction: nextcord.Interaction,
        record_id: int = SlashOption(
            name="record_id",
            description="Record ID to start from (0 for all records)",
            min_value=0,
            required=True,
        ),
    ):
        assert isinstance(interaction.user, nextcord.User | nextcord.Member)
        assert isinstance(interaction.channel, nextcord.TextChannel)

        entries = self.bot.app.ledger.after(id=record_id)
        entry = entries[0] if entries else None

        if entry is None:
            await interaction.send(
                f"No register log found after record ID {record_id}.",
                ephemeral=True,
            )
            return

        embed = nextcord.Embed(
            title=f"Log Entry #{entry.id} - {entry.event.type.value} Found",
            description=f"Event ID: {entry.id}\nOccurred at: {entry.event.occurred_at.astimezone(JST).strftime('%Y-%m-%d %H:%M:%S %Z')}\nOperator: <@{entry.event.operator}>",
            color=nextcord.Color.blue(),
        ).set_footer(
            text=f"register_log|{interaction.id}|{self.bot.app.conf['lease_label']}"
        )

        match entry.event:
            case OpenEvent():
                embed.add_field(
                    name="Event Type",
                    value="Register Opened",
                    inline=False,
                )
                embed.add_field(
                    name="Cash Count",
                    value=f"Total Cash: {entry.event.cash_count.total()} yen\nExpected Cash: {self.bot.app.ledger.expected_cash()} yen\nDifference: {entry.event.cash_count.total() - self.bot.app.ledger.expected_cash()} yen",
                    inline=False,
                )
                embed.add_field(
                    name="Cash Detail",
                    value="\n".join(
                        f"- {name.split('_')[1]} yen: {getattr(entry.event.cash_count, name)} {'bill(s)' if name in ('yen_1000', 'yen_5000', 'yen_10000') else 'coin(s)'}"
                        for name in CashCount.model_fields.keys()
                    ),
                    inline=False,
                )
            case CloseEvent():
                embed.add_field(
                    name="Event Type",
                    value="Register Closed",
                    inline=False,
                )
                embed.add_field(
                    name="Cash Count",
                    value=f"Total Cash: {entry.event.cash_count.total()} yen\nExpected Cash: {self.bot.app.ledger.expected_cash()} yen\nDifference: {entry.event.cash_count.total() - self.bot.app.ledger.expected_cash()} yen",
                    inline=False,
                )
                embed.add_field(
                    name="Cash Detail",
                    value="\n".join(
                        f"- {name.split('_')[1]} yen: {getattr(entry.event.cash_count, name)} {'bill(s)' if name in ('yen_1000', 'yen_5000', 'yen_10000') else 'coin(s)'}"
                        for name in CashCount.model_fields.keys()
                    ),
                    inline=False,
                )
            case CashCountEvent():
                embed.add_field(
                    name="Event Type",
                    value="Cash Count Reported",
                    inline=False,
                )
                embed.add_field(
                    name="Cash Count",
                    value=f"Total Cash: {entry.event.cash_count.total()} yen\nExpected Cash: {self.bot.app.ledger.expected_cash()} yen\nDifference: {entry.event.cash_count.total() - self.bot.app.ledger.expected_cash()} yen",
                    inline=False,
                )
                embed.add_field(
                    name="Cash Detail",
                    value="\n".join(
                        f"- {name.split('_')[1]} yen: {getattr(entry.event.cash_count, name)} {'bill(s)' if name in ('yen_1000', 'yen_5000', 'yen_10000') else 'coin(s)'}"
                        for name in CashCount.model_fields.keys()
                    ),
                    inline=False,
                )
            case SaleEvent():
                embed.add_field(
                    name="Event Type",
                    value="Sale Event",
                    inline=False,
                )
                embed.add_field(
                    name="Items Sold",
                    value="\n".join(
                        f"- {item.product_id}: {item.quantity} x {item.unit_price} yen = {item.quantity * item.unit_price} yen"
                        for item in entry.event.items
                    ),
                    inline=False,
                )
                embed.add_field(
                    name="Total Sale Amount",
                    value=f"{entry.event.cash_delta} yen",
                    inline=False,
                )
            case VoidEvent():
                embed.add_field(
                    name="Event Type",
                    value="Void Sale Event",
                    inline=False,
                )
                embed.add_field(
                    name="Voided Sale Event ID",
                    value=f"{entry.event.ref_event_id}",
                    inline=False,
                )
                embed.add_field(
                    name="Voided Reason",
                    value=entry.event.reason,
                    inline=False,
                )
            case RefundEvent():
                embed.add_field(
                    name="Event Type",
                    value="Refund Item  Event",
                    inline=False,
                )
                embed.add_field(
                    name="Refunded Item",
                    value="\n".join(
                        f"- {item.product_id}: {item.quantity} x {item.unit_price} yen = {item.quantity * item.unit_price} yen"
                        for item in entry.event.items
                    ),
                    inline=False,
                )
                embed.add_field(
                    name="Refund Reason",
                    value=entry.event.reason,
                    inline=False,
                )
            case _:
                embed.add_field(
                    name="Event Type",
                    value=f"Unknown Event Type: {entry.event.type.value}",
                    inline=False,
                )

        await interaction.send(
            embed=embed,
            ephemeral=True,
        )

def setup(bot: BotApp):
    bot.add_cog(Register(bot))
