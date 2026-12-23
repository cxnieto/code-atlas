from .cart import Cart


class App:
    def get(self, path):
        return lambda f: f


app = App()


@app.get("/carts/{cart_id}/total")
def cart_total(cart_id):
    def helper():
        return Cart().add(10).checkout()

    return helper()
