from agent_runtime.agent.use_case import ToolRef, UseCase, load_prompt

USE_CASE = UseCase(
    name="file_assistant",
    prompt=load_prompt(__file__),
    tools=(ToolRef("files", "search_document", needs_approval=False),),
)
