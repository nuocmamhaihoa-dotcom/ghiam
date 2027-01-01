"""Graph API field bundles — chỉ request field cần thiết để giảm quota."""

PAGE_POST_FIELDS = ",".join(
    [
        "id",
        "message",
        "story",
        "created_time",
        "permalink_url",
        "full_picture",
        "status_type",
        "is_published",
        "shares",
        "attachments{title,description,url,media_type,target{id}}",
        "comments.limit(0).summary(true)",
        "reactions.limit(0).summary(true)",
    ]
)

PAGE_METADATA_FIELDS = "id,name,username,link,fan_count,followers_count"