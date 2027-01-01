// The picture code Sui Northern asks for. The person types it themselves.
const { visit, handler } = require("./_sngpl");
module.exports = handler(async () => {
  const start = await visit("login.jsp?mdids=85"), picture = await visit("captcha-image.jpg", start.session);
  return { session: picture.session, image: "data:image/jpeg;base64," + picture.body.toString("base64") };
});
