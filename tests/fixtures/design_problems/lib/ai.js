const OpenAI = require("openai");

const openai = new OpenAI();

async function reply(message) {
  const completion = await openai.chat.completions.create({
    model: "gpt-4o-mini",
    messages: [{ role: "user", content: message }],
  });
  return completion.choices[0].message.content;
}

module.exports = { reply };
