import asyncio
import os
import typing

import aiofiles
import pydantic
import yaml

from .lock import NamedLock

if typing.TYPE_CHECKING:
    from ..pos import POSService


class ProductMaster(pydantic.BaseModel):
    products: list["Product"]
    discounts: list["Discounts"] = []


class ProductItem(pydantic.BaseModel):
    product_name: str
    quantity: int

class Product(pydantic.BaseModel):
    id: int
    name: str
    price: int
    category: str = ""
    enabled: bool = True
    items: list[ProductItem] = []


class DiscountTake(pydantic.BaseModel):
    category: str
    quantity: int


class Discounts(pydantic.BaseModel):
    id: int
    name: str
    discount: int
    enabled: bool = True
    take: list[DiscountTake] = []

class ProductManager:
    def __init__(self, pos: "POSService", filename: str):
        self.pos = pos
        self.filename = filename
        self.master: ProductMaster | None = None
        self.products: list[Product] = []
        self.discounts: list[Discounts] = []
        self.__save_lock = NamedLock("product_manager_save_lock")

    async def load(self):
        async with aiofiles.open(self.filename, "r", encoding="utf-8") as f:
            content = await f.read()
            data = yaml.safe_load(content)
            self.master = ProductMaster(**data)
            self.products = self.master.products
            self.discounts = self.master.discounts

    def get_product(self, product_id: int) -> Product | None:
        for product in self.products:
            if product.id == product_id:
                return product
        return None

    def set_product(self, product: Product):
        for i, p in enumerate(self.products):
            if p.id == product.id:
                self.products[i] = product
                return
        self.products.append(product)

    def get_discount(self, discount_id: int) -> Discounts | None:
        for discount in self.discounts:
            if discount.id == discount_id:
                return discount
        return None

    def set_discount(self, discount: Discounts):
        for i, d in enumerate(self.discounts):
            if d.id == discount.id:
                self.discounts[i] = discount
                return
        self.discounts.append(discount)

    async def save(self):
        async with self.__save_lock:
            self.master = ProductMaster(
                products=self.products,
                discounts=self.discounts
            )
            data = self.master.model_dump()
            content = yaml.safe_dump(data, allow_unicode=True)
            async with aiofiles.open(f"{self.filename}.tmp", "w", encoding="utf-8") as f:
                await f.write(content)
                await f.flush()
                await asyncio.to_thread(os.fsync, f.fileno())
            await asyncio.to_thread(os.replace, f"{self.filename}.tmp", self.filename)
