---
title:  Large Language Models
summary:  Details of various large language models available for use in CodeHelp.
category:  Using CodeHelp
---

# Large Language Models

CodeHelp can use several different large language models to generate responses.
By default, the following models are available in CodeHelp.
(Costs and response times are estimated here for uses of the "Q&A" tool.  The
cost of tutor chats varies greatly based on chat length, but these estimates
indicate the *relative* costs in most cases.)

| Model | Avg cost per 100 queries | Average response time | Notes |
| ----- | ------------------------ | ----------------- | ----- |
| **Google Gemini 3.5 Flash-Lite** | US$0.53 | 6 seconds | Inexpensive and useful, but will occasionally be inaccurate. |
| **Google Gemini Helium** | US$1.07 | 5 seconds | The best Gemini model from Google in terms of quality and price. |
| **OpenAI GPT-5.6 Luna** | US$0.14 | 6 seconds | Very inexpensive and good enough for most undergraduate classes. |
| **OpenAI GPT-6.2 Sol** | US$0.70 | 5 seconds | Higher quality responses than Luna at a higher price; often more concise. |

Additional custom models can be added from your <a href="/profile/">profile
page</a> for [manually created classes](manual_class_creation); any
OpenAI-compatible API endpoint can be used.

## Recommendations

All of the above models will produce quality responses for the majority of
queries and chats in undergraduate classes.  The larger, more expensive models
will be more able to handle more niche, esoteric topics or more complex or
subtle issues.  The improvement over smaller models will be minor in those
cases, though (the smaller models will usually still be directionally helpful),
and they may not be worth the added cost.

Even larger frontier models from OpenAI and Google will produce some of the
highest quality responses available, but the improvement over the recommended
models above will be relatively small, especially relative to their slower
generation and higher costs.  They're probably not worth the cost and latency
except for graduate-level classes, niche topics, and very complex questions.
Most classes and students are unlikely to see a useful difference in responses
between these and the above models.  They are not provided as options by
default, but you can always configure one as a custom model for your own
classes if you want to try it.
